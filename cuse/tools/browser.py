"""browser_*: a Chrome tab, read and driven through agent/web's Page.

docs/designs/harness.md, "Tools (phase 1)", "The compact page" and "After an
action". One browser link per run, in ctx.state["browser"] (a Page), opened by
the first browser_open as cuse.toml's [browser] use says: `own` (cuse's own
Chrome profile), `everyday` (the person's running Chrome, over CDP) or
`headless` (no window). Tests put a Page there themselves.

Every action reports whether it took effect, what changed, a dialog or a new
tab, and the controls that are new, never the whole page unless the action
moved to a new one. Ids are observe.js's own; an id is checked against the
page before any input (the guard), so a stale one is refused, not misclicked.
"""
from __future__ import annotations

import atexit
import contextlib
import inspect
import json
import os
import re
import time
import urllib.parse
from pathlib import Path

from agent import effects, timing
from agent.native import stop
from agent.web.page import Page, PageChanged, cdp_key, fingerprint, own_id, script

from ..types import Context, Tool, ToolResult
from . import browser_files, browser_press
from . import browser_render as render
from .. import held, judged, provenance
from ..device_choice import choose
from .registry import params, register
from .stopped import facts_unless_stopped, unless_stopped

SECRET_LABEL = re.compile(r"password|passcode|one[- ]time|\botp\b|\bcvv\b|\bcvc\b|card number|"
                          r"security code", re.I)
# The whole label, not a word in it: "Password hint" and "Username (forgot password?)" are ordinary fields.
PASSWORD_LABEL = re.compile(r"\W*(?:(?:(?:re-?)?enter|(?:re)?type|repeat|confirm|choose|create|your|the|a|my|current|existing|old|new|"
                            r"account|login|log-?in|sign-?in|e-?mail|user|admin|master|network|wi-?fi)\s+)*"
                            r"pass(?:word|phrase|code)\W*(?:(?:required|optional|mandatory)\W*)?", re.I)
KEY_NAMES = {"escape": "esc", "return": "enter", "control": "ctrl", "del": "delete",
             "arrowdown": "down", "arrowup": "up", "arrowleft": "left", "arrowright": "right",
             "pgup": "pageup", "pgdn": "pagedown", "spacebar": "space", " ": "space"}

# Page text from the top of the view down (browser_read text), or only what is
# in view (a `both` read). observe.js keeps only the text in view, and a reader
# wants the rest of the article; it also counts text scrolled off to the side
# (a header's 230 clipped links), which a person does not see.
TEXT_JS = script("""(([limit, viewOnly]) => {
  const page = $(document), squash = s => (s || '').replace(/\\s+/g, ' ').trim();
  const blockOf = n => { let e = n.parentElement;
    while (e && e !== page.body && getComputedStyle(e).display.startsWith('inline')) e = $(e).parentElement;
    return e; };
  const w = page.createTreeWalker(page.body, NodeFilter.SHOW_TEXT), range = page.createRange();
  const out = []; let last = null, size = 0, total = 0;
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const p = n.parentElement, t = squash(n.textContent);
    if (!t || !p || $(p).closest('script,style,noscript,template') ||
        !$(p).checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) continue;
    range.selectNodeContents(n);
    const r = range.getBoundingClientRect();
    if (!r.width || !r.height || r.bottom <= 0 || r.right <= 0 || r.left >= innerWidth) continue;
    if (viewOnly && r.top >= innerHeight) continue;
    total += t.length + 1;
    if (size > limit) continue;
    const b = blockOf(n);
    if (b === last && out.length) out[out.length - 1] += ' ' + t; else out.push(t);
    last = b; size += t.length + 1;
  }
  return {text: out.join('\\n'), total, above: scrollY > 0};
})""")

# Where a phrase is (browser_find): up to five places, each with the control
# that holds it or the two nearest it, among the ids the last read gave.
FIND_JS = script("""(([want, ids]) => {
  const c = window.__cuse, page = $(document), low = want.toLowerCase(), hits = [];
  const els = ids.map(i => [i, c && c.nodes.get(i)]).filter(([, e]) => e && $(e).isConnected);
  const mid = r => [r.x + r.width / 2, r.y + r.height / 2];
  const w = page.createTreeWalker(page.body, NodeFilter.SHOW_TEXT);
  let count = 0;
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const p = n.parentElement;
    if (!p || $(p).closest('script,style,noscript,template') || !n.data.toLowerCase().includes(low)) continue;
    const r = $(p).getBoundingClientRect();
    if (!r.width || !r.height) continue;
    count++;
    if (hits.length >= 5) continue;
    let b = p;
    while ($(b).parentElement && b !== page.body && ($(b).innerText || '').length < want.length + 80) b = $(b).parentElement;
    const t = ($(b).innerText || n.data).replace(/\\s+/g, ' ').trim(), at = t.toLowerCase().indexOf(low);
    const snip = at < 0 ? n.data.trim().slice(0, 160) : t.slice(Math.max(0, at - 70), at + want.length + 70);
    const own = (els.filter(([, e]) => $(e).contains(p)).pop() || [null])[0];
    const [x, y] = mid(r);
    const near = els.filter(([i]) => i !== own).map(([i, e]) => {
      const [a, b2] = mid($(e).getBoundingClientRect()); return [Math.hypot(a - x, b2 - y), i]; })
      .sort((a, b) => a[0] - b[0]).slice(0, 2).map(([, i]) => i);
    hits.push({snip, own, near, where: r.bottom <= 0 ? 'above' : r.top >= innerHeight ? 'below' : 'in view'});
  }
  return {count, hits};
})""")


# What a control (by id, or itself; the focused element when id is null) would submit, for the gate:
# whether it is a text field, whether it is its form's submit button, and the form's own
# submit button label, where the form sends to, its name and whether it calls itself a search.
# `hosts` is every place it can send to: its own action and each submit button's formaction, ""
# for one that is no http address. The form's members are never read as form.x: a field named
# "action" would stand in their place (open issue 85).
FORM_JS = script("""(([id]) => {
  const c = window.__cuse, page = $(document), e = id === null ? page.activeElement : id.nodeType ? id : c && c.nodes.get(id);
  if (!e || e === page.body || e === page.documentElement) return null;
  const attr = (x, n) => Element.prototype.getAttribute.call(x, n);
  const tag = $(e).tagName.toLowerCase(), type = ($(e).type || '').toLowerCase();
  const name = x => x ? ($(x).getAttribute('aria-label') || $(x).innerText || (x === e && type === 'password' ? '' : $(x).value) || $(x).title || $(x).alt || '')
    .replace(/\\s+/g, ' ').trim().slice(0, 80) : '';
  const field = $(e).isContentEditable || tag === 'textarea' || (tag === 'input' &&
    !['button', 'submit', 'reset', 'image', 'checkbox', 'radio', 'file', 'range', 'color', 'hidden'].includes(type));
  const form = $(e).form || $(e).closest('form');
  const submits = x => ['submit', 'image'].includes(($(x).type || '').toLowerCase());
  const submitter = !!form && submits(e) && ['button', 'input'].includes(tag);
  const out = {field, submitter, label: name(e), role: $(e).getAttribute('role') || (field ? 'textbox' : tag)};
  if (field && tag !== 'input') out.lines = true;
  if (tag === 'input' && type === 'password') out.password = true;       // now, whatever its role or the last read say
  if (!form) return out;
  const doc = $(e).ownerDocument, buttons = [...$(Node.prototype.getRootNode.call(form)).querySelectorAll('button, input')]
    .filter(x => x.form === form && submits(x));
  const to = (x, n) => {
    try {
      const u = new URL(attr(x, n) || doc.location.href, $(doc).baseURI);
      return /^https?:$/.test(u.protocol) ? u.host : '';
    } catch (_) { return ''; }
  };
  const own = to(form, 'action'), button = submitter ? e : buttons[0];
  const given = buttons.filter(x => attr(x, 'formaction') !== null);
  out.form = {button: name(button), host: given.includes(button) ? to(button, 'formaction') : own,
              hosts: [...new Set([own, ...given.map(x => to(x, 'formaction'))])],
              name: attr(form, 'aria-label') || attr(form, 'name') || '',
              search: attr(form, 'role') === 'search' || !!Element.prototype.querySelector.call(form, 'input[type=search]')};
  return out;
})""")


# Adds to FORM_JS's answer `sent`: the forms with a filled-in password that go to another host than their page's,
# as [{to, at}], by what sends them: `press` (a click, a choice, Space) or `enter`. `id` as in FORM_JS, or [x, y]
# for what is at that point, or "*" for any form of the page, where the control is not known beforehand. A click is
# judged by what it hits and everything around that, through shadow roots: submit buttons, labels, and the page's
# inline handlers (one that says submit( counts for every form; any on a button that is no submit button, for the
# form it is in, or for every form when it is in none). `box`: nothing is filled in yet, but the control is itself a password box. A box counts also when
# its text is shown, and when the browser filled it (that value is kept from scripts until somebody touches the
# page, but :autofill says so). What a box holds never leaves the page, nor as the label. The fields are looked at
# only for a form that goes to another host. `unread`: this script failed, so nothing is known (issue 94).
SENT_JS = script("""(([id], out) => {
  try {
    const c = window.__cuse, attr = (x, n) => Element.prototype.getAttribute.call(x, n);
    const type = x => String($(x).type || '').toLowerCase(), tag = x => $(x).tagName.toLowerCase();
    const secret = x => tag(x) === 'input' && (type(x) === 'password' ||
      (['text', 'email', 'tel', 'url', 'search'].includes(type(x)) && (/password/i.test(attr(x, 'autocomplete') || '') ||
       ['name', 'id'].some(n => /(?:^|[^a-z]|txt|user|login|input)(?:pass|pwd)$|passw(?:or)?d[\\W_]?\\d?(?:[\\W_]?(?:input|field|box|text|value))?$/i
         .test(attr(x, n) || '')))));
    const inner = x => { try { return $(x).shadowRoot || x.contentDocument || null; } catch (_) { return null; } };
    let e = null;
    if (Array.isArray(id)) e = c && c.hitAt ? c.hitAt(id[0], id[1]) : $(document).elementFromPoint(id[0], id[1]);
    else if (id === null) {
      e = $(document).activeElement;
      if (e && out && secret(e)) out.label = attr(e, 'aria-label') || attr(e, 'title') || '';
      for (let r; e && (r = inner(e)) && $(r).activeElement; ) e = $(r).activeElement;
    } else if (id !== '*') e = c && c.nodes.get(id);
    if (!e && id !== '*') return out;
    const submits = x => ['button', 'input'].includes(tag(x)) && ['submit', 'image'].includes(type(x));
    const auto = x => { try { return $(x).matches(':autofill'); } catch (_) { return false; } };
    const pictures = new Map();             // a form's own list leaves its image buttons out: looked for once a root
    const buttons = f => {                  // in page order: the first is the one Enter presses
      const root = Node.prototype.getRootNode.call(f);
      if (!pictures.has(root)) pictures.set(root, [...$(root).querySelectorAll('input[type=image i]')]);
      return [...[...$(f).elements].filter(submits), ...pictures.get(root).filter(x => x.form === f)]
        .sort((a, b) => a.compareDocumentPosition(b) & 4 ? -1 : 1);
    };
    const goes = (f, b, box) => {           // form f sent by its button b (null: by none)
      const given = (n, m) => b && attr(b, n) !== null ? attr(b, n) : attr(f, m);
      if ((given('formmethod', 'method') || '').toLowerCase() === 'dialog') return [];
      const doc = $(f).ownerDocument;
      let to = null;
      try { to = new URL(given('formaction', 'action') || doc.location.href, $(doc).baseURI); } catch (_) { return []; }
      if (!/^https?:$/.test(to.protocol) || to.host === doc.location.host) return [];
      const filled = [...$(f).elements].some(x => secret(x) && (!!$(x).value || auto(x)));
      return filled || box ? [{to: to.host, at: doc.location.hostname, ...(filled ? {} : {box: true})}] : [];
    };
    const every = () => {
      const near = c ? [...c.nodes.values()].filter(x => $(x).isConnected).map(x => $(x).form) : [];
      return [...new Set([...$(document).querySelectorAll('form'), ...near])].filter(Boolean)
        .flatMap(f => [null, ...buttons(f)].flatMap(b => goes(f, b)));
    };
    const around = x => {                   // x and all a click on it goes through, as the event does
      const all = [];                       // only a shadow root has a host: a document's may be a form of that name
      const host = n => { const r = Node.prototype.getRootNode.call(n); return $(r).nodeType === 11 ? r.host : null; };
      for (; x; x = $(x).assignedSlot || $(x).parentElement || host(x)) {
        if (all.length > 10000) throw new Error('too deep');
        all.push(x);
      }
      return all;
    };
    const does = (all, names) => all.map(x => names.map(n => attr(x, n) || '').join(' ')).join(' ').trim();
    const SUBMIT = /submit\\s*\\(/i, CLICK = ['onclick', 'onmousedown', 'onmouseup', 'onpointerdown', 'onpointerup'];
    const pressed = all => {
      const el = all.find(x => ['button', 'input', 'select'].includes(tag(x))), label = !el && all.find(x => tag(x) === 'label');
      const on = el || (label && $(label).control);
      if (on && submits(on) && $(on).form) return goes($(on).form, on);
      const toggles = on && (tag(on) === 'select' || ['checkbox', 'radio'].includes(type(on)));
      const link = all.find(x => tag(x) === 'a' && /^\\s*javascript:/i.test(attr(x, 'href') || ''));
      if (SUBMIT.test(does(all, CLICK) + ' ' + (link ? attr(link, 'href') : '') + ' ' + (toggles ? does(around(on), ['onchange', 'oninput']) : '')))
        return every();
      const at = all.findIndex(x => tag(x) === 'form');
      const button = all.find(x => tag(x) === 'button' || (tag(x) === 'input' && type(x) === 'button') || attr(x, 'role') === 'button');
      const form = button && ($(button).form || all[at]);
      const near = at < 0 ? all.filter(x => !['body', 'html'].includes(tag(x))) : all.slice(0, at);
      if (!button || !does(near, CLICK)) return [];
      return form ? goes(form, null) : every();
    };
    let press = [], enter = [];
    if (id === '*') press = enter = every();
    else {
      const ways = [around(e)];
      if (typeof id === 'number' && c.reachable) {              // what the click will hit, in e or on its label
        const r = c.rectOf(e), [ok, , at] = c.reachable(e, r);
        const hit = ok && c.hitAt(r.x + r.width * at[0], r.y + r.height * at[1]);
        if (hit && hit !== e) ways.push(around(hit));
        else if (!ok) ways.push(...[...$(e).querySelectorAll('button, input')].map(around));    // not in view yet
      }
      if (id === null && type(e) === 'radio')       // an arrow key picks another of its group
        ways.push(...[...$(Node.prototype.getRootNode.call(e)).querySelectorAll('input[type=radio i]')]
          .filter(x => x !== e && x.form === e.form && x.name === e.name).map(around));
      press = enter = ways.flatMap(pressed);
      const field = tag(e) === 'input' && !['button', 'submit', 'image', 'reset', 'file'].includes(type(e));
      if (field || tag(e) === 'textarea' || $(e).isContentEditable) {
        enter = SUBMIT.test(does(around(e), ['onkeydown', 'onkeypress', 'onkeyup'])) ? every() : [];
        if (field && $(e).form) enter.push(...goes($(e).form, buttons($(e).form)[0] || null, secret(e)));
        if (id === null && !['checkbox', 'radio'].includes(type(e))) press = [];                // a space is typed
      }
    }
    if (press.length || enter.length) out = {...out, sent: {press, enter}};
  } catch (_) { out = {...out, unread: true}; }
  return out;
})""")


def available() -> bool:
    """A Chrome or Edge this machine can start or reach."""
    from agent import browser as programs
    return programs.pick() is not None


def browser_name(ctx: Context) -> str:
    """"chrome" or "edge": [browser] program, else the first that is installed (browser-setup.md 1)."""
    from agent import browser as programs
    return programs.pick((getattr(getattr(ctx, "config", None), "browser", None) or {}).get("program")) or "chrome"


SET_UP, NOT_NOW = "Set it up", "Not now"


def _agreed_browser(ctx: Context, name: str) -> None:
    """The one question before cuse's own browser is made (browser-setup.md 2); RuntimeError without a yes.
    A profile that is there is the yes of an earlier run."""
    from agent import browser as programs
    from agent.web import hidden
    if programs.is_set_up(name):
        return
    called = programs.BROWSERS[name]["name"]
    if not ctx.state.get("browser_not_now"):
        ask = ctx.state.get("ask_user")
        if ask is None:                             # nobody to ask: only a start that costs no failed sign-in
            if os.name != "nt" or hidden.password_facts() is not None:
                return
            raise RuntimeError(f"cuse's own {called} is not set up on this PC, and nobody is here to agree to it: "
                               "the person can open a page with cuse once, or run python -m agent.browser")
        question = (f"Use {called} for web tasks? cuse opens its own separate {called.split()[-1]} window. "
                    "Your tabs, passwords and sign-ins stay out of it.")
        try:
            answer = ask(question, options=[SET_UP, NOT_NOW], multi=False)
        except TypeError:                           # a surface that takes text only
            answer = ask(f"{question}\n1. {SET_UP}\n2. {NOT_NOW}")
            answer = SET_UP if str(answer or "").strip() == "1" else answer
        if str(answer or "").strip().lower() == SET_UP.lower():
            return
        ctx.state["browser_not_now"] = True         # not asked again in this run
    raise RuntimeError(f"the person did not agree to set up cuse's own {called}, so no browser was started. Do not try "
                       "again in this run: go on without a browser (web_search and web_fetch still read pages), or finish "
                       "and say what is left.")


# ------------------------------------------------------------------ the link

def _by_control(ctx: Context, url: str, **how) -> Page | None:
    """The tab driven by the control program, with [browser] drives = "control" (internal notes, phase 6); None when that
    is not set, or control cannot: then cuse's own code drives it. `how`: agent.web.control_page.ControlPage."""
    if not choose(ctx.config).drives:
        return None
    from agent.web import control_page
    return control_page.open_page(url, **how)


def _open_link(ctx: Context, url: str) -> Page:
    """The run's one browser tab, opened at `url` the way cuse.toml says."""
    use = ((ctx.config.browser if ctx.config else None) or {}).get("use", "own")
    front = getattr(ctx, "depth", 0) == 0      # a sub-agent's tab opens behind, not over the person's work
    if use == "headless":
        page = _by_control(ctx, url)                # its browser ends with the page, or with this process
        if page is None:
            from agent import browser as programs
            from agent.web import hidden
            stack = contextlib.ExitStack()
            cdp = stack.enter_context(hidden.browser(programs.find(browser_name(ctx))))
            ctx.state["browser_stop"] = stack.close
            atexit.register(stack.close)            # never a headless Chrome left behind
            page = Page(cdp, url, visible=False)
        _register_pane(ctx, page)                   # browser-pane.md: a hidden tab may be shown in the app
    elif use == "everyday":
        from agent.web import everyday
        page = _everyday_page(ctx, url, front)
    else:
        from agent import browser as programs
        from agent.web.cdp import CDP
        name = browser_name(ctx)
        _agreed_browser(ctx, name)
        try:
            ws = programs.start(browser=name)
        except SystemExit as e:                     # agent.browser says so with SystemExit
            raise RuntimeError(str(e)) from None
        page = _by_control(ctx, url, ws=ws, visible=front) or Page(CDP(ws), url, visible=front)
    if use != "headless" and hasattr(page, "set_pointer"):
        with contextlib.suppress(Exception):                # display only: never in the way of the run
            page.set_pointer(pointer_mode(ctx))
    ctx.state["browser"] = page
    ctx.state["browser_opened"] = getattr(page, "opened", [])   # the tab ids this run opened: all it closes
    return page


EVERYDAY_NONE = ("your {name} lets cuse in neither way: tick 'Allow remote debugging' at "
                 "{scheme}://inspect/#remote-debugging (your consent, until {name} restarts), or load cuse's "
                 "extension. Until then work the {name} window by app_* or screen_* (UI Automation and sight), "
                 "or set [browser] use = \"own\".")


class ExtensionPage:
    """A tab of the person's Chrome through cuse's extension (agent/web/tab.py), with the few
    Page calls the extension has no way to make answered plainly: no JavaScript dialogs (the
    extension cannot see them), fills one by one, no CDP."""

    cdp = None
    pointer = None

    def __init__(self, tab):
        self._tab = tab
        self.opened = list(getattr(tab, "opened", []))

    def __getattr__(self, name):
        return getattr(self._tab, name)

    def dialog(self):
        return None

    def answer_dialog(self, control, text=None):
        return False, "the extension cannot see a JavaScript dialog: answer it with screen_* or app_*"

    def evaluate(self, expression, await_promise=False):
        return None                 # an extension may not run arbitrary script (Manifest V3): the callers fall back

    def fill_many(self, pairs):
        return [self._tab.act(c, text) for c, text in pairs]

    def point_step(self, words):
        return None


def _everyday_page(ctx: Context, url: str, front: bool):
    """The person's running Chrome, in order (docs/designs/everyday-chrome.md): CDP after they
    allowed it at chrome://inspect; else cuse's extension; else a refusal that names the UI
    Automation and sight tools. Never a new Chrome, never a new profile."""
    from agent.web import control_page, everyday
    name = browser_name(ctx)
    if everyday.endpoint(name) is None and _extension_link(name) is None:
        _let_in(ctx, name)
    asked = False
    if choose(getattr(ctx, "config", None)).drives:
        with contextlib.suppress(control_page.Unavailable):
            ws = everyday.let_control_in(name)
            asked = True                                      # one question to the person, whatever the answer
            page = _by_control(ctx, url, ws=ws, visible=front, shared=True) if ws else None
            if page is not None:
                ctx.state["browser_route"] = "cdp"
                return page
    cdp = None if asked else everyday.connect(name)
    if cdp is not None:
        ctx.state["browser_route"] = "cdp"
        return Page(cdp, url, visible=front, shared=True)     # the person's tabs are never ours to close
    link = _extension_link(name)
    if link is not None:
        from agent.web.tab import Tab
        ctx.state["browser_route"] = "extension"
        return ExtensionPage(Tab.open(link, url))
    ctx.state["browser_route"] = "uia"
    raise RuntimeError(EVERYDAY_NONE.format(name=name.title(), scheme=name))


LET_IN = "Let cuse in"


def _let_in(ctx: Context, name: str) -> None:
    """The person chose their own browser in Settings; cuse turns on what it needs there after one more yes
    (browser-setup.md 5). Without it nothing is changed, and the caller says how to do it by hand."""
    from agent import browser as programs
    from agent.web import everyday
    ask = ctx.state.get("ask_user")
    if os.name != "nt" or ask is None or getattr(ctx, "depth", 0) or ctx.state.get("browser_not_now"):
        return
    called = programs.BROWSERS[name]["name"]
    question = (f"Let cuse work in your own {called}? It can then use every account you are signed in to there. cuse "
                f"opens a new tab and ticks \"Allow remote debugging\" for you; it lasts until {called.split()[-1]} is restarted.")
    try:
        answer = ask(question, options=[LET_IN, NOT_NOW], multi=False)
    except TypeError:                               # a surface that takes text only
        answer = {"1": LET_IN}.get(str(ask(f"{question}\n1. {LET_IN}\n2. {NOT_NOW}") or "").strip(), "")
    ctx.state["browser_not_now"] = True             # asked once in a run, whatever the answer
    if str(answer or "").strip().lower() == LET_IN.lower():
        everyday.tick(name)


def _extension_link(name="chrome"):
    from agent import config as aconfig
    try:
        from agent.web import bridge
        return bridge.link(name, wait=getattr(aconfig, "BRIDGE_WAIT", 2.0))
    except Exception:
        return None


def pointer_mode(ctx: Context) -> str | None:
    """[browser] pointer: "on" (the default), "fast", or None for "off" (docs/designs/live-view.md)."""
    mode = str(((ctx.config.browser if ctx.config else None) or {}).get("pointer", "on")).strip().lower()
    return mode if mode in ("on", "fast") else None


def _step_words(name: str, args: dict, ctx: Context) -> str:
    """The pointer's pill: the step in a few words from summary.py, names from the page in
    quotation marks, at most 60 characters, so a page cannot make it speak in cuse's voice."""
    from .. import summary
    content = None
    c = _control(ctx, args["id"])[0] if args.get("id") not in (None, "", 0) else None
    if c:
        verb = "filled" if name == "browser_fill" else "clicked"
        content = f'{verb} [0] control "{(c.get("label") or "").replace(chr(34), "")}"'
    words = summary.clip(summary.ongoing(summary.summarize(name, args, content).text), 59)
    return words + "”" if words.count("“") > words.count("”") else words   # a cut name stays quoted


def _point_step(name: str, args: dict, ctx: Context) -> None:
    page = ctx.state.get("browser")
    if getattr(page, "pointer", None):
        # Inside do_steps or replay the pointer glides fast (bridge.md section 3); after, as set.
        page.pointer = "fast" if ctx.state.get("fast_steps") else (pointer_mode(ctx) or page.pointer)
        with contextlib.suppress(Exception):
            page.point_step(_step_words(name, args, ctx))


def _register_pane(ctx: Context, page) -> None:
    """Hand a hidden or isolated tab to the app's browser pane (docs/designs/browser-pane.md).
    Only these two: a visible or everyday browser has its own window and is never shown there.
    A sub-agent's tab is not registered: the pane shows the run's own."""
    box = ctx.state.get("pane_box")
    if isinstance(box, dict) and getattr(ctx, "depth", 0) == 0:
        box["page"] = page


def close(ctx: Context) -> None:
    """End of a run: close the tabs the run opened, and a headless Chrome. Page.close closes
    only the tabs it opened or followed, never the person's own; nothing else is closed."""
    page = ctx.state.pop("browser", None)
    ctx.state.pop("browser_seen", None)
    ctx.state.pop("browser_leave", None)
    box = ctx.state.get("pane_box")
    if isinstance(box, dict) and box.get("page") is page:
        box.pop("page", None)                       # the browser pane stops showing it
    for p in (page, *ctx.state.pop("browser_left", ())):
        if p is not None:
            with contextlib.suppress(Exception):
                _close_for_control(ctx, p)
            with contextlib.suppress(Exception):
                p.close()
    end = ctx.state.pop("browser_stop", None)
    ctx.state.pop("browser_isolated", None)
    if end:
        with contextlib.suppress(Exception):
            end()


def _connection_of(ctx: Context, page):
    """cuse's own connection to the browser of a page that control drove."""
    if page.shared:
        from agent.web import everyday
        cdp = everyday.connect(browser_name(ctx))
        if cdp is None:
            raise RuntimeError("the browser did not let cuse in")
        return cdp
    from agent.web.cdp import CDP
    cdp = CDP(page.cdp.url)
    cdp.windowless = page.windowless
    return cdp


def _close_for_control(ctx: Context, page) -> None:
    """The run ends while it goes on without Control: control is not asked to close its page, so cuse closes the tabs this run opened,
    and a throwaway browser, which control started for this page alone."""
    if not getattr(page, "driven_by_control", False) or not stop.without_control():
        return
    cdp = _connection_of(ctx, page)
    try:
        for target in page.opened:
            with contextlib.suppress(Exception):
                cdp.call("Target.closeTarget", targetId=target)     # it may be closed already
        if page.windowless:
            with contextlib.suppress(Exception):
                cdp.call("Browser.close")
    finally:
        if not page.shared:                 # that one is kept for the next run
            cdp.close()


def _follow_pane(ctx: Context, page) -> None:
    """research-pane.md 5: after a take-over the person left another tab shown; the run works
    there from its next browser call. Done here, on the run's own thread and connection."""
    box = ctx.state.get("pane_box")
    if not isinstance(box, dict) or box.get("page") is not page or not box.get("switch_to"):
        return
    target = box["switch_to"]

    def taken():
        if box.get("switch_to") == target:
            del box["switch_to"]
            box.pop("view", None)
    try:
        if target != getattr(page, "target", None) and target in page._page_targets():
            stop.refuse()                   # the choice is kept for when the person starts Control again
            taken()
            page._attach(target, own=True)
            page.tabs |= page._page_targets()
            page.settle()
    except stop.ControlStopped:
        raise
    except Exception:
        pass
    taken()


def _leave_control(ctx: Context) -> None:
    """The run goes on while Control is stopped (agent/native/stop.py): a tab control drove is driven by cuse from here on. What was
    read is forgotten, so the run looks before it acts: the last input may have arrived."""
    page = ctx.state.get("browser")
    if not getattr(page, "driven_by_control", False) or not stop.without_control():
        return
    ctx.state.pop("browser", None)
    ctx.state.pop("browser_seen", None)
    ctx.state.setdefault("browser_left", []).append(page)       # what is left of it goes at the end (close)
    try:
        ours = Page.existing(_connection_of(ctx, page), page.target, visible=page.visible)
    except stop.ControlStopped:
        raise
    except Exception as e:
        raise RuntimeError(f"control had this page and is stopped, and cuse could not take it over ({e}): call browser_open") from None
    ours.shared, ours.opened = page.shared, page.opened         # the tabs this run opened stay its own to close
    ctx.state["browser"] = ours
    box = ctx.state.get("pane_box")
    if isinstance(box, dict) and box.get("page") is page:
        box["page"] = ours
    if ours.visible:
        with contextlib.suppress(Exception):
            ours.set_pointer(pointer_mode(ctx))


def _page(ctx: Context) -> Page | None:
    page = ctx.state.get("browser")
    if page is not None:
        if ctx.state.get("browser_leave"):          # a blocked site that could not be left then
            page.navigate("about:blank")
            del ctx.state["browser_leave"]
        _follow_pane(ctx, page)
    if page is not None and not ctx.state.get("surface_read"):
        ctx.state["surface_read"] = lambda: _fresh_read(ctx)
    return page


def _fresh_read(ctx: Context) -> str:
    """For the verifier: the page as it is now, controls and capped text."""
    page = ctx.state.get("browser")
    if page is None:
        return "(no browser page is open)"
    if ctx.state.get("browser_leave"):
        return "(the page is on a site blocked in policy.toml: it is not shown)"
    try:
        stop.refuse()
        return _full(page, _observe(page))
    except stop.ControlStopped as e:
        return f"(the page was not read: {e})"


def _page_text(page: Page, limit: int, view_only: bool) -> dict:
    if page.dialog():
        return {}
    try:
        return page.evaluate(f"({TEXT_JS})({json.dumps([limit, view_only])})") or {}
    except PageChanged:
        return {}


def _full(page: Page, state: dict, mode: str = "both") -> str:
    """The compact read of `state`, with the page's text read to go with it."""
    with timing.timed("observe"):
        return _full_read(page, state, mode)


def _full_read(page: Page, state: dict, mode: str) -> str:
    text = total = None
    if mode in ("both", "text"):
        got = _page_text(page, render.TEXT_ONLY if mode == "text" else render.TEXT_BOTH + 2000,
                         mode == "both")
        text, total = got.get("text"), got.get("total")
        if mode == "text" and got.get("above"):
            text = "[text above the view is left out: browser_scroll up to read it]\n" + (text or "")
    return render.compact(state, mode, text, total, tabs=_tab_count(page))


def _sign(state: dict | None) -> str | None:
    """The page's fingerprint without keyboard focus: a click that only focuses
    a button, or a field that only shows its focus ring, did nothing."""
    if not state:
        return None
    s = {"url": state.get("url", ""), "title": state.get("title", ""), "text": state.get("text", "")}
    s["controls"] = [{k: v for k, v in c.items()
                      if k != "focused" and not (k == "look" and c.get("kind") == "fill")}
                     for c in state.get("controls") or ()]
    return fingerprint(s)


def _landed_blocked(ctx: Context, page: Page, state: dict | None) -> ToolResult | None:
    """[sites] blocked (free-mode.md): the gate judged the address the model gave; a redirect may
    land elsewhere. On a blocked site the page is left at once and nothing of it is shown."""
    from .. import gate
    landed = str((state or {}).get("url") or "")
    site = gate.blocked_in(landed, getattr(ctx, "config", None))
    if not site:
        return None
    ctx.state.pop("browser_seen", None)
    ctx.state["browser_leave"] = True       # until it is left: _page tries again before anything else is done in it
    said = "it was left at once and is not shown."
    try:
        page.navigate("about:blank")
        del ctx.state["browser_leave"]
    except stop.ControlStopped:
        raise
    except Exception:
        said = "it could not be left yet, and is not shown."
    return ToolResult(f"The page went on to {site}, which is on [sites] blocked in policy.toml: {said}", ok=False)


def _look(ctx: Context, page: Page) -> dict:
    """Read the page and keep the read: the ids the next action is checked against."""
    state = _observe(page)
    ctx.state["browser_seen"] = state
    return state


def _observe(page: Page) -> dict:
    """The page as observe.js reads it, with what its file inputs hold when it has any."""
    state = page.observe()
    if state.get("uploads"):
        browser_files.add_details(page, state)
    return state


def _tab_count(page: Page) -> int:
    try:
        return len(page.open_tabs())
    except Exception:
        return 1


def _base(url: str) -> str:
    return (url or "").split("#")[0]


def _no_page() -> ToolResult:
    return ToolResult("No page is open yet: call browser_open(url) first.", ok=False)


def _dialog_open(page: Page) -> ToolResult | None:
    d = page.dialog()
    if not d:
        return None
    return ToolResult(f"The page's own {d.get('type', 'dialog')} box is open: "
                      f"{render.quote(d.get('message', ''), 200)}. Nothing on the page works until it is "
                      "answered: browser_dialog(accept, text).", ok=False, changed=False)


def _control(ctx: Context, cid) -> tuple[dict | None, str]:
    seen = ctx.state.get("browser_seen")
    if not seen:
        return None, "The page has not been read yet: call browser_read, then use an id it lists."
    found = [c for c in seen.get("controls") or () if str(c["id"]) == str(cid) and c.get("kind") != "point"]
    if len(found) > 1:
        return None, f"The id {cid} names more than one control of the last read, so none was used: call browser_read again."
    if found:
        return found[0], ""
    if any(str(u["id"]) == str(cid) for u in browser_files.reachable(seen.get("uploads"))):
        return None, f"{cid} is a file input: attach the file with {browser_files.call(cid)}."
    return None, f"There is no control {cid} in the last read: call browser_read and use an id it lists."


def _safe(name: str, run):
    """Any failure of the layer becomes one line the model can act on, never a traceback. browser_sight and
    browser_devtools take it from here, so Control's stop holds for every browser_* tool."""
    def wrapped(args: dict, ctx: Context) -> ToolResult:
        try:
            _leave_control(ctx)
            _point_step(name, args, ctx)
            return run(args, ctx)
        except PageChanged as e:
            return ToolResult(f"{name}: the page changed ({e}). Check browser_read before trying anything else.",
                              ok=False, uncertain=name not in {"browser_read", "browser_find", "browser_look"})
        except stop.ControlStopped:
            raise                       # unless_stopped says it
        except Exception as e:
            cause = (str(e).strip().splitlines() or [""])[0][:200]
            return ToolResult(f"{name} failed: {type(e).__name__}: {cause}", ok=False,
                              uncertain=name not in {"browser_read", "browser_find", "browser_look", "browser_devtools"})
    return unless_stopped(wrapped)


# ------------------------------------------------------------- after an action

REFUSED = {
    "gone": "control {id} changed since you read the page; call browser_read",
    "changed": "control {id} changed since you read the page; call browser_read",
    "form changed": "the form of control {id} changed since the check, sends to a site the request does not name, or could not be read, so nothing was "
                    "typed; call browser_read",
    "disabled or hidden": "control {id} is disabled or hidden now; call browser_read to see the page as it is",
}


def _refused(c: dict, detail: dict, before: dict) -> ToolResult:
    why = detail.get("why") or "it could not be used"
    if why == "covered":
        text = (f"control {c['id']} is covered by {render.quote(detail.get('by') or 'something', 60)}: "
                "close that first (its own close or decline button, or browser_key Escape), then try again")
    elif why == "no such option":
        text = f"control {c['id']} has no such option now; call browser_read"
    else:
        text = REFUSED.get(why, "control {id} could not be used: " + why).format(id=c["id"])
    return ToolResult(text, ok=False, changed=False, signature=_sign(before))


def _perform(ctx: Context, page: Page, act):
    """Observe after a lost acknowledgement. An unchanged DOM cannot prove non-delivery."""
    before = ctx.state.get("browser_seen")
    try:
        return act()
    except PageChanged:
        if page.dialog():
            return True, {"dialog": page.dialog().get("message", "")}
        page.settle()
        if _sign(page.observe()) != _sign(before):
            return True, {}
        raise


TRY_ANOTHER = "Try another control, or browser_read to see what the page wants first."
QUICK = {"quiet": 0.05, "cap": 0.4}     # a fill or select inside a plan or list (bridge.md 3)


def _report(ctx: Context, page: Page, before: dict, did: str, extra: list[str] = (),
            scrolled: bool = False, quick: bool = False, took: bool = False) -> ToolResult:
    """What an action did: took effect or not, what changed, a dialog or a new
    tab, and the controls that are new. The whole page only after moving to a new one.
    `took`: it is known to have taken effect, whatever the page shows."""
    dialog = page.dialog()
    new_tab = False
    if not dialog:
        # Inside run_plan or do_steps a field filled or an option picked does not load a page:
        # a short quiet is enough, and the plan's own `expect` checks what matters.
        if quick and ctx.state.get("fast_steps"):
            page.settle(**QUICK)
        else:
            page.settle()
        new_tab = page.follow_new_tab()
    after = _look(ctx, page)
    if (refused := _landed_blocked(ctx, page, after)):   # a click or a submit that went to a blocked site
        return refused
    changed = took or new_tab or _sign(after) != _sign(before)
    out = [f"{did}: " + ("it took effect." if changed else "nothing on the page changed.")]
    out += list(extra)
    if dialog:
        out.append(f"The page opened its own {dialog.get('type', 'dialog')} box: "
                   f"{render.quote(dialog.get('message', ''), 200)}. Answer it with "
                   "browser_dialog(accept, text) before anything else.")
        return ToolResult("\n".join(out), changed=True, signature=_sign(after),
                          data={"surprise": "the page opened its own dialog box"})
    # What a list of steps (do_steps, replay) stops at: the model planned it on another page.
    surprise = ("it opened a new tab" if new_tab else
                "the page moved to another site" if _leaves(after.get("url", ""), (before or {}).get("url", ""))
                and (before or {}).get("url") else "")
    if new_tab:
        out.append(f"It opened a new tab, which is now the one worked in ({_tab_count(page)} tabs).")
    if new_tab or _base(after.get("url")) != _base((before or {}).get("url")):
        out += ["", _full(page, after)]         # a new page: the read says it all
    else:
        out += ["- " + render.clean(f) for f in effects.changes(before, after)[:6]
                if not f.startswith("new:")]
        out += _new_controls(before, after, scrolled)
        if scrolled:
            out.append("The page continues below." if after.get("more_below") else
                       "This is the bottom of the page.")
    if not changed and not scrolled:
        out.append(TRY_ANOTHER)
    return ToolResult("\n".join(out), changed=changed, signature=_sign(after),
                      data={"surprise": surprise} if surprise else {})


def _new_controls(before: dict | None, after: dict, scrolled: bool) -> list[str]:
    """Controls that are new since the read before the action (after a scroll:
    newly in view), as compact lines, at most 25."""
    old = {c["id"]: c for c in (before or {}).get("controls") or ()}
    if scrolled:
        new = [c for c in render.usable(after) if c.get("where") == "in view"
               and (old.get(c["id"]) or {}).get("where") != "in view"]
    else:
        new = [c for c in render.usable(after) if c["id"] not in old]
    had = {(u.get("frame"), u["id"]) for u in (before or {}).get("uploads") or ()}
    files = browser_files.lines([u for u in after.get("uploads") or () if (u.get("frame"), u["id"]) not in had])
    if not new:
        return files
    out = ["NOW IN VIEW" if scrolled else "NEW CONTROLS"]
    out += [render.line(c) for c in new[:render.NEW_SHOWN]]
    if len(new) > render.NEW_SHOWN:
        out.append(f"... and {len(new) - render.NEW_SHOWN} more: browser_read")
    return out + files


def _act_on(args: dict, ctx: Context, check, act, describe, quick: bool = False) -> ToolResult:
    """The shared path of click, fill and select: find the control in the last
    read, check it suits the tool, make the input, report."""
    page = _page(ctx)
    if page is None:
        return _no_page()
    if (r := _dialog_open(page)):
        return r
    c, why = _control(ctx, args["id"])
    if c is None:
        return ToolResult(why, ok=False, changed=False)
    if (why := check(c)):
        return ToolResult(why, ok=False, changed=False)
    before = ctx.state["browser_seen"]
    ok, detail = _perform(ctx, page, lambda: act(page, c))
    if not ok:
        return _refused(c, detail, before)
    did, extra = describe(c, detail)
    result = _report(ctx, page, before, did, extra, quick=quick)
    if c.get("kind") == "fill" and detail.get("value") is not None and not _secret(c):
        result.data["value_matches"] = effects.kept(held.typed(args.get("text", ""), ctx), detail["value"])
    return result


def _name(c: dict) -> str:
    return f"[{c['id']}] {render.kind_word(c)} {render.quote(c.get('label') or '')}"


# ------------------------------------------------------------------ the tools

def address(url: str) -> str:
    """The address browser_open goes to: one without a scheme is https ("localhost:8000" too).
    The gate judges this same string."""
    url = (url or "").strip()
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d)", url):
        url = "https://" + url
    return url


def _open_isolated(ctx: Context, url: str) -> Page:
    """The run's tab in an isolated browser (computer-use-next.md 6): a seeded throwaway profile,
    headless, one at a time on this PC, stopped and deleted when the run ends (close)."""
    from agent import browser as programs
    from agent.web import hidden
    if ctx.state.get("browser") is not None:
        close(ctx)                  # the run's own tabs only; then the isolated one is the run's
    page = _by_control(ctx, url, alone=True)
    if page is None:
        stack = contextlib.ExitStack()
        try:
            cdp = stack.enter_context(hidden.isolated(programs.find(browser_name(ctx))))
        except BaseException:
            stack.close()
            raise
        ctx.state["browser_stop"] = stack.close
        atexit.register(stack.close)
        page = Page(cdp, url, visible=False)
    _register_pane(ctx, page)
    ctx.state["browser"] = page
    ctx.state["browser_isolated"] = True
    ctx.state["browser_opened"] = getattr(page, "opened", [])
    return page


def browser_open(args: dict, ctx: Context) -> ToolResult:
    url = address(args["url"])
    if args.get("isolated") and not ctx.state.get("browser_isolated"):
        from agent.web import hidden
        try:
            page = _open_isolated(ctx, url)
        except (hidden.Busy, hidden.NotStarted) as e:
            return ToolResult(f"The isolated browser was not started: {e}.", ok=False)
        state = _look(ctx, page)
        if (refused := _landed_blocked(ctx, page, state)):
            return refused
        return ToolResult("In an isolated browser (a throwaway profile, deleted when the run ends; none of "
                          "the person's sign-ins).\n" + _full(page, state), changed=True, signature=_sign(state))
    page = _page(ctx)
    before = ctx.state.get("browser_seen")
    if page is None:
        page = _open_link(ctx, url)
        _page(ctx)
    else:
        if (r := _dialog_open(page)):
            return r
        page.navigate(url)
    state = _look(ctx, page)
    if (refused := _landed_blocked(ctx, page, state)):
        return refused
    return ToolResult(_full(page, state),
                      changed=_sign(state) != _sign(before), signature=_sign(state))


def browser_read(args: dict, ctx: Context) -> ToolResult:
    page = _page(ctx)
    if page is None:
        return _no_page()
    mode = args.get("mode") or "both"
    if mode not in ("controls", "text", "both"):
        return ToolResult(f"mode must be controls, text or both, not {mode!r}", ok=False)
    state = _look(ctx, page)
    return ToolResult(_full(page, state, mode), signature=_sign(state))


def browser_click(args: dict, ctx: Context) -> ToolResult:
    def check(c):
        if c["kind"] == "select":
            return f"control {c['id']} is a dropdown: use browser_select({c['id']}, option)"
        return ""
    page = ctx.state.get("browser")
    watched = browser_files.watch(page, ctx.state.get("browser_seen"))
    r = _act_on(args, ctx, check, lambda page, c: page.act(c),
                lambda c, d: (f"clicked {_name(c)}",
                              ["It is a field: it has the focus now, and browser_fill types into it."]
                              if c["kind"] == "fill" else []))
    if watched and (said := browser_files.asked(page)):
        r.text = r.text.replace(TRY_ANOTHER, "").rstrip() + "\n" + said
    return r


def _paths(args: dict) -> list[str]:
    given = args.get("paths")
    return [str(p) for p in (given if isinstance(given, (list, tuple)) else [given]) if str(p or "").strip()]


def _real_files(args: dict, ctx: Context) -> list:
    """The files browser_upload would attach: absolute, `..` and links followed. The gate judges
    these, and the page is given these."""
    from ..gate import hides_file, own_share
    from .files import resolve
    # Resolving a network path to this PC makes Windows sign in to it: refused by its text alone, and so
    # is a form (\\\\?\\UNC\\...) that such a path can hide in.
    texts = [(w, os.path.expandvars(w.strip().strip("\"'"))) for w in _paths(args)]      # as `resolve` reads them
    return [p if own_share(p := Path(os.path.normpath(t))) or hides_file(p) else resolve(w, ctx) for w, t in texts]


def browser_upload(args: dict, ctx: Context) -> ToolResult:
    """Give files to a file input (docs/designs/harness.md, "Files given to a page")."""
    def no(why: str) -> ToolResult:
        return ToolResult(f"{why}. Nothing was attached.", ok=False, changed=False)
    page = _page(ctx)
    if page is None:
        return _no_page()
    if (r := _dialog_open(page)):
        return r
    before, cid = ctx.state.get("browser_seen"), args.get("id")
    if not before:
        return no("The page has not been read yet: call browser_read, then use the id of a FILE INPUT")
    rows = before.get("uploads") or []
    u = next((u for u in browser_files.reachable(rows) if str(u["id"]) == str(cid)), None)
    if u is None:
        here = ", ".join(f"[{x['id']}] {render.quote(x['label'], 40)}" for x in browser_files.reachable(rows)[:8])
        return no(f"{cid} is not a file input of the last read. " + (
            f"Its file inputs: {here}" if here else
            "The page's file input is in a frame from another site, where no tool can attach a file: ask_user" if rows else
            "This page shows none: press what adds or opens the upload, or call browser_read"))
    files = _real_files(args, ctx)
    if not files:
        return no("Give at least one file in paths")
    from ..gate import hides_file
    if hidden := next((p for p in files if hides_file(p)), None):
        return no(f"{hidden} is a path form that hides which file it is: give the plain path")
    if u.get("folder"):
        return no(f"File input {cid} takes a whole folder, which no tool can give: ask_user so the person does")
    if len(files) > 1 and not u.get("multiple"):
        return no(f"File input {cid} takes one file, and {len(files)} were given")
    for p in files:
        if p.is_dir():
            return no(f"{p} is a folder: give the files in it by name")
        if not p.is_file():
            return no(f"There is no file {p}")
    judged = (ctx.state.get("browser_files") or {}).get(str(args.get("paths")))
    if judged is not None and judged != [str(p) for p in files]:
        return no("What these paths lead to changed since it was checked: call browser_upload again")
    if getattr(page, "gives_files", False):         # still the input that was read, in the page that was read
        now = browser_files.details(page, [u["id"]]).get(u["id"]) or {"gone": True}
        if now.get("gone") or now["mark"] != u.get("mark"):
            return no(f"File input {cid} is gone or the page is another one now: call browser_read")
    ok, detail = page.upload(u["id"], files)
    held = detail.get("files")
    if not ok and "held" not in detail:
        return no("File input {} could not be given a file: {}".format(
            cid, "it is gone; call browser_read" if detail.get("why") == "gone" else detail.get("why")))
    host = provenance.host_of(before.get("url") or "")      # the gate: this site was given them, and may name them now
    ctx.state.setdefault("browser_uploaded", set()).update((host, str(p)) for p in files)
    names = browser_files.names(p.name for p in files)
    if ok:
        extra = [f"The input holds {browser_files.names(held)} now."] if held else \
            ["The page went on by itself before the input could be read again."]
    elif not detail["held"]:
        extra = ["The input is empty again: the page took the file at once or turned it down. Check that the page names it."]
    else:
        extra = [f"The input holds {browser_files.names(detail['held'])} now, not what was given."]
    if (other := browser_files.other_type(u.get("accept") or "", files)):
        extra.append(f"It asks for {render.quote(u['accept'], 60)}, which {browser_files.names(other)} is not: "
                     "the site may refuse it.")
    return _report(ctx, page, before, f"attached {names} to [{cid}] file input {render.quote(u.get('label'))}", extra,
                   took=True)


def upload_facts(args: dict, ctx: Context) -> dict:
    """For the gate: the page, and each file as it would really be attached."""
    seen = ctx.state.get("browser_seen") or {}
    u = next((u for u in seen.get("uploads") or () if str(u["id"]) == str(args.get("id"))), {})
    return {"role": "file", "label": render.clean(u.get("label") or ""), "url": seen.get("url", ""), "leaves_site": False,
            "secret": False, "title": _title(ctx), "uploads": [str(p) for p in _real_files(args, ctx)]}


def browser_fill(args: dict, ctx: Context) -> ToolResult:
    text, submit = str(args["text"]), bool(args.get("submit"))

    def check(c):
        if c["kind"] != "fill":
            return (f"control {c['id']} is a {c.get('role')}, not a field: "
                    + ("use browser_select" if c["kind"] == "select" else "use browser_click"))
        if _secret(c) and not _given(text, ctx, c):
            return (f"control {c['id']} asks for {c.get('secret') or 'a password or code'}, which is never "
                    "typed for the person unless their request gave it for this site: call ask_user so "
                    "the person types it themself")
        return ""

    def act(page, c):
        # A held placeholder ({{password_1}}) becomes the person's value here, after the gate and
        # never in a result: the session writes it back as the placeholder (cuse/held.py). Only
        # a text that is exactly one placeholder the person gave; never one inside longer text.
        ok, detail = _type_in(ctx, page, c, held.typed(text, ctx))
        if ok and submit:
            try:
                page.key("Enter")
            except PageChanged:
                pass                        # Enter sent the page on its way
        return ok, detail

    def describe(c, detail):
        now = detail.get("value")
        if _secret(c) or held.value_of(text, ctx) is not None:   # never in the result, nor the log
            return (f"filled {_name(c)}" + (" and pressed Enter" if submit else ""),
                    ["The field holds a value now (a secret: not shown)."] if now else [])
        if now is None:
            extra = []
        elif effects.kept(text, now):
            extra = [f"The field holds {render.quote_value(now)} now."]
        else:
            extra = [f"The field holds {render.quote_value(now)}, not what was typed: it cut or changed "
                     "the text, so typing it again will not help."]
        return f"filled {_name(c)}" + (" and pressed Enter" if submit else ""), extra

    return _act_on(args, ctx, check, act, describe, quick=not submit)


def browser_fill_form(args: dict, ctx: Context) -> ToolResult:
    """O13: several fields in one call. Every field is checked first, as browser_fill checks one;
    one that fails refuses the whole call before anything is typed."""
    fields = [f for f in args.get("fields") or [] if isinstance(f, dict)]
    if not fields:
        return ToolResult("fields is empty: give [{id, text}, ...].", ok=False)
    page = _page(ctx)
    if page is None:
        return _no_page()
    if (r := _dialog_open(page)):
        return r
    todo = []
    for f in fields:
        c, why = _control(ctx, f.get("id"))
        text = str(f.get("text") or "")
        if c is None:
            return ToolResult(why + " Nothing was filled.", ok=False, changed=False)
        if c["kind"] != "fill":
            return ToolResult(f"control {c['id']} is a {c.get('role')}, not a field. Nothing was filled.",
                              ok=False, changed=False)
        if _secret(c) and not _given(text, ctx, c):
            return ToolResult(f"control {c['id']} asks for {c.get('secret') or 'a password or code'}, which is "
                              "never typed for the person unless their request gave it for this site: call "
                              "ask_user so the person types it themself. Nothing was filled.", ok=False,
                              changed=False)
        todo.append((c, held.typed(text, ctx)))      # exactly one given placeholder: the value
    before = ctx.state["browser_seen"]
    done = []
    # One page call for the plain fields of the top page (speed, second pass); any field it did
    # not fill exactly, and secret, formatted or framed fields, are typed one by one as before.
    secret = set(held.of(ctx).values())
    quick = [(c, text) for c, text in todo if not c.get("frame") and not _secret(c) and not c.get("format")
             and text not in secret and not _persons_secret(text, ctx)
             and c.get("role") in ("textbox", "searchbox") and hasattr(page, "fill_many")]
    matches = []
    filled = set()
    if len(quick) > 1:
        try:
            for (c, text), (ok, detail) in zip(quick, page.fill_many(quick)):
                if ok:
                    filled.add(c["id"])
                    matches.append(effects.kept(text, detail["value"]) if detail.get("value") is not None else None)
        except PageChanged:
            return ToolResult("Form changed during entry. Inspect the fields before continuing.", uncertain=True)
    for c, text in todo:
        if ctx.cancel.is_set():
            return ToolResult("Form entry stopped.", ok=False, uncertain=bool(done or filled))
        if c["id"] in filled:
            done.append(_name(c))
            continue
        ok, detail = _perform(ctx, page, lambda c=c, text=text: _type_in(ctx, page, c, text))
        if not ok:
            r = _refused(c, detail, before)
            if done or filled:
                r.mark_uncertain("Form entry was partial.")
            r.text += (f" (filled before it: {', '.join(done)})" if done else "")
            return r
        now = detail.get("value")
        matches.append(effects.kept(text, now) if now is not None and not _secret(c) else None)
        if _secret(c) or text in secret or now is None or effects.kept(text, now):
            done.append(_name(c))
        else:
            done.append(f"{_name(c)} (holds {render.quote(now, 60)}, not what was typed)")
    result = _report(ctx, page, before, f"filled {len(done)} fields", ["- " + d for d in done], quick=True)
    result.data["value_matches"] = False if False in matches else None if None in matches else True
    return result


def form_facts(args: dict, ctx: Context) -> dict:
    """Each field is judged exactly as a browser_fill of it would be."""
    parts = []
    for f in args.get("fields") or []:
        if isinstance(f, dict):
            one = {"id": f.get("id"), "text": str(f.get("text") or "")}
            parts.append((one, control_facts(one, ctx)))
    seen = ctx.state.get("browser_seen") or {}
    empty = {"role": "", "label": "", "url": seen.get("url", ""), "leaves_site": False, "secret": False}
    return dict(empty, parts=parts) if parts else empty


def browser_select(args: dict, ctx: Context) -> ToolResult:
    want = str(args["option"]).strip()
    chosen = {}

    def check(c):
        if c["kind"] == "fill":
            return (f"control {c['id']} is a text field, not a dropdown: type into it with browser_fill "
                    "(a list of suggestions may then appear to click)")
        if c["kind"] != "select":
            return (f"control {c['id']} is a {render.kind_word(c)}, not a native dropdown: press it with "
                    "browser_click; if it opens a list (a custom dropdown), read the page and "
                    "browser_click the option")
        opts = c.get("options") or []
        low = want.casefold()
        match = [o for o in opts if o["label"].casefold() == low or o["value"].casefold() == low] \
            or [o for o in opts if low in o["label"].casefold()]
        if len(match) != 1:
            names = " | ".join(render.short(o["label"], 40) for o in opts[:30])
            return (f"{'no' if not match else 'more than one'} option of control {c['id']} matches "
                    f"{want!r}; its options: {names}")
        chosen["option"] = match[0]
        return ""

    return _act_on(args, ctx, check, lambda page, c: page.act(c, option=chosen["option"]),
                   lambda c, d: (f"selected {render.quote(chosen['option']['label'])} in {_name(c)}", []),
                   quick=True)


def _keys(text: str) -> list[str]:
    """"Down Down Enter", "ctrl+a", "Escape" -> the names Page.shortcut takes."""
    out = []
    for part in text.replace(",", " ").split():
        names = [KEY_NAMES.get(k.lower(), k.lower()) for k in part.split("+")]
        cdp_key(names[-1])                  # ValueError for a key it does not know
        out.append("+".join(names))
    return out


def browser_key(args: dict, ctx: Context) -> ToolResult:
    page = _page(ctx)
    if page is None:
        return _no_page()
    if (r := _dialog_open(page)):
        return r
    try:
        keys = _keys(str(args["keys"]))
    except (ValueError, KeyError) as e:
        return ToolResult(f"{e}: use key names like Enter, Escape, Tab, ArrowDown, PageDown, ctrl+a, "
                          "shift+Tab; several keys apart by spaces", ok=False, changed=False)
    if not keys:
        return ToolResult("no keys given", ok=False, changed=False)
    before = ctx.state.get("browser_seen") or _look(ctx, page)
    if (was := judged.take("browser_key", args, ctx)) is not None and (why := judged.changed(was, _key_facts(args, ctx))):
        return ToolResult(why, ok=False, changed=False)
    for k in keys:
        try:
            page.shortcut(k)
        except PageChanged:
            if page.dialog():
                break
        page.settle(quiet=0.1, cap=0.8)
    return _report(ctx, page, before, "pressed " + " ".join(keys))


GESTURES = ("double", "triple", "right", "hover", "ctrl", "shift", "drag")
GESTURE_WORDS = {"double": "double-clicked", "triple": "triple-clicked", "right": "right-clicked",
                 "hover": "pointed at", "ctrl": "Ctrl-clicked", "shift": "Shift-clicked"}


def browser_gesture(args: dict, ctx: Context) -> ToolResult:
    """A double, triple or right click, a hover, a Ctrl- or Shift-click, or a drag onto another
    control, by id (docs/designs/free-mode.md, "Step 4"): Page.gesture, checked as a click is."""
    how = str(args.get("how") or "")
    if how not in GESTURES:
        return ToolResult(f"how must be one of {', '.join(GESTURES)}", ok=False, changed=False)
    target = {}

    def check(c):
        if c.get("frame"):
            return (f"control {c['id']} is inside a frame: use browser_point with the target in words "
                    "for a gesture there")
        if how != "drag":
            return ""
        if args.get("to") is None:
            return "a drag needs `to`: the id of the control to drop it on"
        t, why = _control(ctx, args["to"])
        if t is None:
            return why
        if t.get("frame"):
            return f"control {t['id']} is inside a frame: use browser_point to drag there"
        if t["id"] == c["id"]:
            return "`to` is the control itself: give the control to drop it on"
        target["to"] = t
        return ""

    def act(page, c):
        if not hasattr(page, "gesture"):
            return False, {"why": "this browser cannot make gestures: use browser_point"}
        return page.gesture(c, how, target.get("to"))

    def describe(c, detail):
        if how == "drag":
            return (f"dragged {_name(c)} onto {_name(target['to'])}",
                    ["The page's own drag and drop received it."] if detail.get("dropped") else [])
        return f"{GESTURE_WORDS[how]} {_name(c)}", []
    return _act_on(args, ctx, check, act, describe)


def gesture_facts(args: dict, ctx: Context) -> dict:
    """A gesture is judged as a click on its control; a drag also names where it drops."""
    out = control_facts(args, ctx)
    if args.get("how") not in ("hover", "right", "drag"):
        out["action"] = "click"
    else:
        out.pop("password_to", None)                # these press no button
        out.pop("password_unread", None)
    if args.get("how") == "drag" and args.get("to") is not None:
        t, _ = _control(ctx, args["to"])
        if t is not None:
            out.update(to_label=render.clean(t.get("label") or ""), to_role=t.get("role", ""))
    return out


def browser_scroll(args: dict, ctx: Context) -> ToolResult:
    page = _page(ctx)
    if page is None:
        return _no_page()
    if (r := _dialog_open(page)):
        return r
    way = args["direction"]
    if way not in ("up", "down", "left", "right"):
        return ToolResult("direction must be up, down, left or right", ok=False, changed=False)
    before = ctx.state.get("browser_seen") or _look(ctx, page)
    panel = int(args.get("id") or 0)
    if panel:
        if not page.scroll_in(panel, way):
            return ToolResult(f"{panel} did not move: it is at its end that way, or does not scroll on "
                              "its own (0 scrolls the page)", changed=False, signature=_sign(before))
        did = f"scrolled panel {panel} {way}"
    else:
        page.scroll(way)
        did = f"scrolled the page {way}"
    return _report(ctx, page, before, did, scrolled=True)


def browser_find(args: dict, ctx: Context) -> ToolResult:
    page = _page(ctx)
    if page is None:
        return _no_page()
    if (r := _dialog_open(page)):
        return r
    want = " ".join(str(args["text"]).split())
    if not want:
        return ToolResult("give the words to look for", ok=False)
    state = _look(ctx, page)
    rows = {c["id"]: c for c in render.usable(state) if not c.get("frame")}
    got = page.evaluate(f"({FIND_JS})({json.dumps([want, list(rows)])})") or {}
    if not got.get("count"):
        return ToolResult(f"{want!r} is not on this page (its text, as shown). Try other words, "
                          "or another page.", signature=_sign(state))
    out = [f"{want!r} appears in {got['count']} place{'s' if got['count'] > 1 else ''}"
           + (" (first 5):" if got["count"] > 5 else ":")]
    for n, h in enumerate(got["hits"], 1):
        out.append(f"{n}. ({h['where']}) {render.quote(h['snip'], 200)}")
        if h.get("own") in rows:
            out.append("   in " + render.line(rows[h["own"]]))
        for i in h.get("near") or ():
            if i in rows:
                out.append("   near " + render.line(rows[i]))
    out.append("A control is scrolled into view when it is used; browser_scroll shows the text itself.")
    return ToolResult("\n".join(out), signature=_sign(state))


def browser_tabs(args: dict, ctx: Context) -> ToolResult:
    page = _page(ctx)
    if page is None:
        return _no_page()
    action, index = args["action"], int(args.get("index") or 0)
    from ..policy import mode as rule
    every = rule("foreign_tabs", ctx.config) == "allow"      # free-mode.md: every tab, not only the run's
    tabs = page.open_tabs(every) if every else page.open_tabs()
    if action == "list":
        out = [f"{n}. {'(here) ' if t['here'] else ''}{render.quote(t['title'], 80)} {t['url'][:120]}"
               for n, t in enumerate(tabs, 1)]
        return ToolResult("\n".join(out) or "(no tabs)")
    if (r := _dialog_open(page)):
        return r
    before = ctx.state.get("browser_seen")
    if action == "switch":
        if not 1 <= index <= len(tabs):
            return ToolResult(f"there is no tab {index}: browser_tabs list numbers them 1 to {len(tabs)}",
                              ok=False, changed=False)
        page.switch_tab(tabs[index - 1]["id"], every) if every else page.switch_tab(tabs[index - 1]["id"])
        did = f"switched to tab {index}"
    elif action == "close":
        if index and not 1 <= index <= len(tabs):
            return ToolResult(f"there is no tab {index}: browser_tabs list numbers them 1 to {len(tabs)}",
                              ok=False, changed=False)
        if index and not tabs[index - 1]["here"]:
            page.switch_tab(tabs[index - 1]["id"], every) if every else page.switch_tab(tabs[index - 1]["id"])
        if not (page.close_tab(every) if every else page.close_tab()):
            return ToolResult("that tab is not one this run opened, or it is the only one: it stays open",
                              ok=False, changed=False)
        did = "closed the tab"
    elif action == "back":
        if not page.back():
            return ToolResult("there is no page before this one in this tab", ok=False, changed=False)
        did = "went back"
    else:
        return ToolResult("action must be list, switch, close or back", ok=False)
    state = _look(ctx, page)
    changed = _sign(state) != _sign(before)
    return ToolResult(f"{did}.\n" + _full(page, state),
                      changed=changed, signature=_sign(state))


def browser_dialog(args: dict, ctx: Context) -> ToolResult:
    page = _page(ctx)
    if page is None:
        return _no_page()
    d = page.dialog()
    if not d:
        return ToolResult("No dialog of the page's own is open.", ok=False, changed=False)
    accept, text = bool(args["accept"]), str(args.get("text") or "")
    before = ctx.state.get("browser_seen")
    if d.get("type") == "prompt" and accept:
        page.answer_dialog({"id": "dialog:text"}, text)
    ok, detail = page.answer_dialog({"id": "dialog:ok" if accept else "dialog:cancel"})
    if not ok:
        return ToolResult(f"the dialog could not be answered: {detail.get('why')}", ok=False)
    return _report(ctx, page, before, f"answered the {d.get('type', 'dialog')} box with "
                   + ("OK" if accept else "Cancel"))


# ------------------------------------------------------------------ the facts

def _site(host: str) -> str:
    return ".".join((host or "").lower().split(".")[-2:])


def _leaves(href: str, page_url: str) -> bool:
    """Does following `href` go to another website than the page's?"""
    target = urllib.parse.urlparse(href or "")
    if target.scheme not in ("http", "https") or not target.hostname:
        return False
    here = urllib.parse.urlparse(page_url or "").hostname
    return not here or _site(target.hostname) != _site(here)


def _given(text: str, ctx: Context, c: dict) -> bool:
    """The person's own request gave this exact secret for the site of the page (gaps item 1); the
    gate made the same check before the call."""
    from ..gate import goal_secret
    url = (ctx.state.get("browser_seen") or {}).get("url", "")
    return goal_secret(text, url, ctx, str(c.get("secret") or ""))


def _secret(c: dict) -> bool:
    return bool(c.get("secret") or c.get("role") == "password"
                or (c.get("kind") == "fill" and SECRET_LABEL.search(c.get("label") or "")))


def _password_box(c: dict, info: dict | None, given: bool) -> str:
    """"real": an <input type=password>, as read or as the page says now (`info`: FORM_JS), whatever its ARIA role; "shown": one
    whose text is shown, so its type is text, by what goes in (`given`: the goal's password), its autocomplete or its whole
    label (issue 93); "": neither."""
    if c.get("role") == "password" or (info or {}).get("password"):
        return "real"
    shown = given or c.get("secret") == "a password" or PASSWORD_LABEL.fullmatch(c.get("label") or "")
    return "shown" if c.get("kind") == "fill" and shown else ""


def _persons_secret(text: str, ctx: Context) -> bool:
    """`text` is a secret by the person's words: held, or given as the password."""
    from ..gate import goal_password
    return held.value_of(text, ctx) is not None or goal_password(text, ctx)


def _form_info(ctx: Context, cid, keys=()) -> dict | None:
    """FORM_JS on the page for control `cid` (None: the focused element), or None when the
    page cannot say (no page, a cross-origin frame, a busy page). For the focused element and for places
    ([[x, y], ...]) also which control `keys` or a click there presses (browser_press.PRESS_JS)."""
    page = ctx.state.get("browser")
    if page is None:
        return None
    try:
        if page.dialog():
            return None
    except Exception:  # noqa: BLE001
        pass                                        # evaluate says whether the page can be asked
    return _asked(ctx, lambda: page.evaluate(_form_question(cid, keys)))


def _asked(ctx: Context, ask) -> dict | None:
    """The page's answer to _form_question. On a page where the last read saw a password box a quick failure is tried
    once more (a timeout is not: it was waited for already), then marked in ctx.state for _password_to: not knowing
    where that goes is not a yes."""
    seen = any(_shows_password(c) for c in (ctx.state.get("browser_seen") or {}).get("controls") or ())
    began = time.monotonic()
    for last in (False, True) if seen else (True,):
        try:
            got = ask() or None
        except NotImplementedError:                 # a frame in a tab driven by control: never asked
            return None
        except Exception:
            got = {"unread": True}
        if not (got or {}).get("unread"):
            return got
        if seen and (last or time.monotonic() - began > 1):
            ctx.state["browser_unread"] = True
            break
    if got.get("field"):
        got["label"] = ""                           # it may be what a password box holds
    return got if len(got) > 1 else None


def _shows_password(c: dict) -> bool:
    """Was it a password box when the page was last read?"""
    return bool(_password_box(c, None, False))


def _form_question(cid, keys=()) -> str:
    """FORM_JS and SENT_JS, and PRESS_JS where a key or a place names no control, in one call to the page."""
    if cid is None or isinstance(cid, list):
        return f"({browser_press.PRESS_JS})({json.dumps([cid, list(keys)])}, {FORM_JS}, {SENT_JS})"
    at = json.dumps([cid])
    return f"({SENT_JS})({at}, ({FORM_JS})({at}))"


def _frame_info(ctx: Context, cid, frame: str) -> dict | None:
    """_form_info in a cross-origin frame; None also in a tab driven by control, which cannot ask one."""
    return _asked(ctx, lambda: ctx.state["browser"].frame_evaluate(frame, _form_question(cid)))


def _password_frames(ctx: Context) -> set[str]:
    """The cross-origin frames in which the last read saw a password box: only those are asked, so that a click in
    any other frame costs nothing more."""
    return {c["frame"] for c in (ctx.state.get("browser_seen") or {}).get("controls") or ()
            if c.get("frame") and _shows_password(c)}


def _password_to(ctx: Context, infos, how: str, typed: bool = False) -> dict:
    """{"password_to": [[host, its page's host], ...]}: where the call sends a filled-in password, whoever filled it,
    when that is another host (SENT_JS); `typed`: the call itself types into the box first. `password_unread`: a page
    with a password box could not say."""
    rows = [s for i in infos for s in ((i or {}).get("sent") or {}).get(how) or () if typed or not s.get("box")]
    out = {"password_to": [[str(s["to"]), str(s["at"])] for s in rows]} if rows else {}
    return dict(out, password_unread=True) if ctx.state.pop("browser_unread", False) else out


def _password_anywhere(ctx: Context) -> dict:
    """_password_to for any form of the page and its frames: which control the call presses is not known."""
    return _password_to(ctx, [_form_info(ctx, "*"), *(_frame_info(ctx, "*", f) for f in _password_frames(ctx))], "press")


def _type_in(ctx: Context, page, c: dict, text: str) -> tuple:
    """page.act for a text. When the gate let a password in because of where its form sends
    (gate._password_stays), the same places are read again right before the text goes in; a page that
    clicks and types in one call (ControlPage) is asked just before that call. A secret that was
    judged as going into an ordinary field is looked at too: the click may make that a password box."""
    from ..gate import _password_stays, person_texts
    sends = ctx.state.setdefault("browser_sends", {})
    secret = _persons_secret(text, ctx)
    if not (secret or _secret(c)):                  # an ordinary text: what an earlier call left is not its
        sends.pop(str(c["id"]), None)
    judged = sends.get(str(c["id"]))
    if judged is None and (not (secret or _secret(c)) or c.get("frame")):
        return page.act(c, text=text)

    def sure():                                     # judged []: the box was in no form
        info = _form_info(ctx, c["id"])
        if judged is None:
            if info is None:                        # a busy page: only the person's secret waits for it
                return not secret
            return (not info.get("password") or _password_stays(
                {"sends_to": (info.get("form") or {}).get("hosts")}, person_texts(ctx)))
        return info is not None and ((info.get("form") or {}).get("hosts") or []) == judged
    if "sure" in inspect.signature(page.act).parameters:
        out = page.act(c, text=text, sure=sure)
    else:
        out = page.act(c, text=text) if sure() else (False, {"why": "form changed"})
    sends.pop(str(c["id"]), None)      # kept when the page changed under it: asked again
    return out


def _nearest_button(ctx: Context, cid) -> str:
    """The label of the button nearest control `cid` in page order (after it first), from the
    last read: what a form without a submit button of its own is sent with, most likely."""
    rows = render.usable(ctx.state.get("browser_seen") or {})
    at = next((n for n, c in enumerate(rows) if str(c["id"]) == str(cid)), None)
    if at is None:
        return ""
    for c in rows[at + 1:] + rows[:at][::-1]:
        if c.get("role") == "button" and c.get("label"):
            return render.clean(c["label"])
    return ""


def _form_words(info: dict | None, ctx: Context, cid) -> str:
    """A short description of the form a call submits: its own submit button and where it sends,
    else the nearest button."""
    form = (info or {}).get("form")
    if form and (form.get("button") or form.get("host")):
        out = "search form" if form.get("search") else "form"
        if form.get("name"):
            out += f" {render.quote(form['name'], 60)}"
        if form.get("button"):
            out += f" with button {render.quote(form['button'], 60)}"
        return out + (f" (sends to {form['host']})" if form.get("host") else "")
    near = _nearest_button(ctx, cid) if cid is not None else ""
    lead = "search form, " if form and form.get("search") else ""
    return f"({lead}no submit button of its own; the nearest button is {render.quote(near, 60)})" if near \
        else f"({lead}no submit button found)"


def _title(ctx: Context) -> str:
    return render.short(render.clean((ctx.state.get("browser_seen") or {}).get("title") or ""), 120)


def control_facts(args: dict, ctx: Context, known: dict | None = None) -> dict:
    """What the gate needs about the control a call acts on, from the last read; for a fill with
    submit, or a click on a form's submit button, also what it submits. For a fill of a secret
    field, with submit or not, `sends_to`: every host its form can send to, when the page could say.
    `password_box`: it fills a password box (_password_box); `no_form`: the page says that box is in none.
    `known`: a press, and what the page has said of the control (FORM_JS): it is not asked again, nor where a password goes."""
    from ..gate import goal_password
    seen = ctx.state.get("browser_seen") or {}
    page_url = seen.get("url", "")
    if known is None:
        ctx.state.pop("browser_unread", None)
    c = None
    if "id" in args:
        c, _ = _control(ctx, args["id"])
    if c is None:
        return {"role": "", "label": "", "url": page_url, "leaves_site": False, "secret": False}
    href = c.get("href") or ""
    out = {"role": c.get("role", ""), "label": render.clean(c.get("label") or ""),
           "url": href or page_url, "leaves_site": _leaves(href, page_url), "secret": _secret(c),
           "title": _title(ctx)}
    if c.get("secret"):
        out["secret_what"] = str(c["secret"])      # a password, a one-time code, card details
    if out["label"] == out["role"] and c.get("kind") != "fill":
        out["unnamed"] = True                      # observe.js puts the role where a control has no name
    if "checked" in c and c.get("kind") != "fill":
        out["checked"] = bool(c["checked"])        # so a click is judged as turning it on or off
    if known is not None:
        return dict(out, submits=True, form=_form_words(known, ctx, c["id"])) if known.get("submitter") else out
    filling = "text" in args
    submit = filling and bool(args.get("submit"))
    given = filling and _persons_secret(str(args["text"]), ctx)     # the person's secret, in whatever field
    if submit or (filling and out["secret"]) or given or (not filling and c.get("kind") == "click"):
        info = None if c.get("frame") else _form_info(ctx, c["id"])
        password = given and goal_password(str(args["text"]), ctx)
        box = _password_box(c, info, password) if filling else ""
        if box and info is None and not c.get("frame"):          # a busy page is asked once more
            time.sleep(0.2)
            info = _form_info(ctx, c["id"])
            box = _password_box(c, info, password)
        if box:
            out["goal_password"] = password
            out["password_box"] = box
            out["secret"] = out["secret"] or box == "real"
            if info is not None and "form" not in info:
                out["no_form"] = True
        if filling and (out["secret"] or box) and (hosts := ((info or {}).get("form") or {}).get("hosts")):
            out["sends_to"] = hosts
        if submit or (not filling and (info or {}).get("submitter")):
            out.update(submits=True, form=_form_words(info, ctx, c["id"]))
        if submit or not filling:
            if c.get("frame") in _password_frames(ctx):
                info = _frame_info(ctx, own_id(c), c["frame"])
            out.update(_password_to(ctx, [info], "enter" if submit else "press", typed=bool(args.get("text"))))
    if c.get("kind") == "select":                   # choosing may send the form
        info = _form_info(ctx, c["id"]) if not c.get("frame") else \
            _frame_info(ctx, own_id(c), c["frame"]) if c["frame"] in _password_frames(ctx) else None
        out.update(_password_to(ctx, [info], "press"))
    return out


def _page_facts(label_of):
    def facts(args: dict, ctx: Context) -> dict:
        seen = ctx.state.get("browser_seen") or {}
        return {"role": "", "label": label_of(args), "url": seen.get("url", ""),
                "leaves_site": False, "secret": False}
    return facts


def _choosing(last: list[str], ctx: Context) -> list[int]:
    """Which of these keys (an arrow, a letter) can change a dropdown or a radio button, and so send a form that goes on
    change: the one with the focus at the last read, or on a page with a password box one that Tab may reach."""
    rows = (ctx.state.get("browser_seen") or {}).get("controls") or ()
    choices = [c for c in rows if c.get("kind") == "select" or c.get("role") == "radio"]
    if not choices:
        return []
    known = any(c.get("focused") for c in rows)
    if not any(c.get("focused") for c in choices) and (known and "tab" not in last or not any(map(_shows_password, rows))):
        return []
    return [n for n, k in enumerate(last) if k not in ("tab", "esc")]


def _key_facts(args: dict, ctx: Context) -> dict:
    """browser_key: Enter (alone or with a modifier) while a text field has the focus can send
    what the field holds, a form or a chat message, so it is reported as a submit. `press`: the
    control that Enter or Space presses, as browser_click's facts have it (browser_press)."""
    out = _page_facts(lambda a: str(a.get("keys", "")))(args, ctx)
    try:
        keys = _keys(str(args.get("keys") or ""))
    except (ValueError, KeyError):
        return out                                  # the tool refuses it anyway
    last = [k.split("+")[-1] for k in keys]
    acts = [n for n, k in enumerate(last) if k in ("enter", "space")] or _choosing(last, ctx)
    if not acts:
        return out
    ctx.state.pop("browser_unread", None)
    named = [k if len(one) == 1 or k == "shift+tab" else one for k, one in zip(keys, last)]      # ctrl+a is no letter
    info = _form_info(ctx, None, named)
    pressed = browser_press.by_keys(ctx, info, named)
    if "tab" in last[:acts[-1]]:                       # the focus moves first: to which control is not known
        out.update(_password_anywhere(ctx))
    else:
        how, typed = "enter" if "enter" in last else "press", any(len(k) == 1 for k in keys)
        in_frame = (info or {}).get("role") in ("iframe", "frame")
        there = [_frame_info(ctx, None, f) for f in _password_frames(ctx)] if in_frame else []
        out.update(_password_to(ctx, [info, *there], how, typed))
    field, then = bool((info or {}).get("field")), pressed.get("then") or ""
    tab = next((n for n, k in enumerate(named) if k in ("tab", "shift+tab")), len(named))
    sent = next((n for n, k in enumerate(named[:tab]) if k == "enter"), None) if field else None
    if sent is not None:                            # the field's own Enter comes first: what is pressed later is named after it
        pressed, then = {}, browser_press.rest(named, sent, True, bool(info.get("lines")))
    elif pressed.get("press") and not (pressed["press"].get("unsure") and "enter" in last and field):
        return dict(out, press=pressed["press"])
    elif field and "enter" in last and not pressed.get("submit"):
        then = judged.keys(named)                   # an Enter after a Tab: in which control is not known
    info = pressed.get("submit") or info
    if "enter" not in last or not info or not (info.get("field") or pressed):
        return out
    if then:
        out["then"] = then
    seen = ctx.state.get("browser_seen") or {}
    focused = next((c for c in seen.get("controls") or () if c.get("focused")), None)
    out.update(role=info.get("role") or "textbox", label=render.clean(info.get("label") or ""),
               title=_title(ctx), submits=True,
               form=_form_words(info, ctx, focused["id"] if focused else None))
    return out


def _dialog_facts(args: dict, ctx: Context) -> dict:
    page = ctx.state.get("browser")
    d = (page.dialog() if page is not None else None) or {}
    return {"role": "dialog", "label": render.clean(d.get("message", "")),
            "url": (ctx.state.get("browser_seen") or {}).get("url", ""), "leaves_site": False,
            "secret": False}



def _field_type(c: dict) -> str:
    """The field's type as the page itself says (observe.js), never as the model says."""
    if c.get("role") == "password":
        return "password"
    if c.get("secret") == "a one-time code":
        return "one-time-code"
    if c.get("role") in ("textbox", "combobox", "searchbox"):
        return "text"
    return str(c.get("role") or "other")


def browser_sign_in(args: dict, ctx: Context) -> ToolResult:
    """Type a saved sign-in's user name, password or code into a field (bridge.md 4, tick A).
    The secret goes from the vault to the page; it never reaches a result, the log or a model.
    The page's address, the field's frame and its type are read from the browser now."""
    from .. import vault
    what = str(args.get("what") or "")
    if what not in ("user", "password", "code"):
        return ToolResult("what is user, password or code.", ok=False, changed=False)
    page = _page(ctx)
    if page is None:
        return _no_page()
    state = dict(ctx.state)
    state["visible"] = bool(getattr(page, "visible", False)) and bool(ctx.state.get("visible", True))
    why = vault.may_use(state, int(getattr(ctx, "depth", 0) or 0), ctx.state.get("locks"),
                        "" if state["visible"] else "headless")
    if why:
        return ToolResult(f"Nothing was typed: {why}. Call ask_user so the person signs in themself.",
                          ok=False, changed=False)
    try:
        top = str(page.evaluate("location.href") or "")
    except Exception:
        return ToolResult("Nothing was typed: the page's address could not be read.", ok=False, changed=False)
    root = getattr(ctx.config, "root", None) or "."
    try:
        entry = vault.find(root, top, str(args.get("user") or ""))
    except vault.Refused as e:
        return ToolResult(str(e), ok=False, changed=False)
    if entry is None:
        options = vault.choices(root, top)
        return ToolResult("No saved sign-in fits this page" + (
            f"; there are several: {json.dumps(options)}. Give `user`." if options else
            ": ask the person (ask_user) to sign in themself or to save one in Settings."), ok=False, changed=False)
    c, err = _control(ctx, args["id"])
    if c is None:
        return ToolResult(err, ok=False, changed=False)
    frame_url = ""
    if c.get("frame"):
        try:
            rows = {r["targetId"]: r for r in page.cdp.call("Target.getTargets")["targetInfos"]}
            frame_url = str(rows[c["frame"]]["url"])
        except Exception:
            return ToolResult("Nothing was typed: the frame the field is in could not be checked.",
                              ok=False, changed=False)
    try:
        secret = vault.secret_for(entry, what, top, frame_url, _field_type(c), state,
                                  int(getattr(ctx, "depth", 0) or 0), ctx.state.get("locks"), "")
    except vault.Refused as e:
        return ToolResult(str(e), ok=False, changed=False)
    before = ctx.state["browser_seen"]
    ok, _detail = _perform(ctx, page, lambda: page.act(c, text=secret))
    _detail = None                                  # it may hold the field's value
    if not ok:
        return ToolResult(f"Nothing was typed into {_name(c)}: the page did not take it.", ok=False, changed=False)
    word = {"user": "the user name", "password": "the password", "code": "the code"}[what]
    out = _report(ctx, page, before, f"typed {word} of the saved sign-in for {vault.for_model(entry)['site']} "
                  f"into {_name(c)} (not shown)", [])
    if what != "user" and secret:
        # A code in a plain text field can show in the page read after it: never in a result.
        out.text = out.text.replace(secret, "•••")
        seen = ctx.state.get("browser_seen")
        if isinstance(seen, dict):
            for ctl in seen.get("controls") or ():
                if isinstance(ctl.get("value"), str) and secret in ctl["value"]:
                    ctl["value"] = ctl["value"].replace(secret, "•••")
            if isinstance(seen.get("text"), str):
                seen["text"] = seen["text"].replace(secret, "•••")
    secret = ""
    return out


# ------------------------------------------------------------------ registration

ID = {"type": "integer", "description": "a control's id from the last browser_read"}

TOOLS = [
    ("browser_open", "Open a web address in the run's browser tab and return the page read. Use it to "
     "start on a site or go to a known address. isolated=true opens it in a throwaway browser profile "
     "(none of the person's sign-ins; deleted at the end of the run).",
     {"url": {"type": "string"}, "isolated": {"type": "boolean", "description": "a throwaway profile"}},
     browser_open, "act", lambda a, c: {"url": address(a.get("url", "")), "opens": True}, ("isolated",)),
    ("browser_read", "Read the page: 'controls' lists every usable control with its id, 'text' gives "
     "the page text from the top of the view, 'both' gives controls and a shorter text.",
     {"mode": {"type": "string", "enum": ["controls", "text", "both"]}}, browser_read, "read", None),
    ("browser_click", "Click a control (button, link, checkbox, radio, tab, item) by its id.",
     {"id": ID}, browser_click, "act", control_facts),
    ("browser_fill", "Replace what a text field holds with `text`; submit=true presses Enter after. "
     "Reports what the field holds afterwards.",
     {"id": ID, "text": {"type": "string"}, "submit": {"type": "boolean"}}, browser_fill, "act",
     control_facts),
    ("browser_fill_form", "Fill several text fields in one call, in order: fields=[{id, text}, ...]. "
     "Presses no Enter; click the form's button after. Faster than one browser_fill per field.",
     {"fields": {"type": "array", "items": {"type": "object", "properties": {"id": ID, "text": {"type": "string"}},
                                            "required": ["id", "text"], "additionalProperties": False}}},
     browser_fill_form, "act", form_facts),
    ("browser_select", "Choose an option of a dropdown (a 'select' control) by its label.",
     {"id": ID, "option": {"type": "string"}}, browser_select, "act", control_facts),
    ("browser_upload", "Attach files from this PC to a file input of the page (a FILE INPUT line of browser_read, "
     "also one hidden behind an upload button). Clicking such a button does nothing: use this instead. Reports "
     "what the input holds afterwards; the form's own button then sends it.",
     {"id": {"type": "integer", "description": "a FILE INPUT's id from the last browser_read"},
      "paths": {"type": "array", "items": {"type": "string"},
                "description": "the files; relative paths start in the working folder"}},
     browser_upload, "act", upload_facts),
    ("browser_key", "Press keys on the page, e.g. 'Escape', 'Enter', 'ArrowDown ArrowDown Enter', "
     "'ctrl+a'. Goes to the control that has the focus.",
     {"keys": {"type": "string"}}, browser_key, "act", _key_facts),
    ("browser_gesture", "A gesture on a control by its id: how='double' or 'triple' (click), 'right' "
     "(context menu), 'hover' (point at it: opens a hover menu or tip), 'ctrl' or 'shift' (click with "
     "the key held: add to or extend a selection), or 'drag' with to=<id> to drop it on (reorder a "
     "list, move a card, a slider onto a mark).",
     {"id": ID, "how": {"type": "string", "enum": list(GESTURES)},
      "to": {"type": "integer", "description": "for a drag: the control to drop it on"}},
     browser_gesture, "act", gesture_facts, ("to",)),
    ("browser_scroll", "Scroll the page (id 0) or a panel that scrolls on its own (its PANEL id) up or "
     "down (or left and right, for something wider than the screen) by most of a screen.",
     {"direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
      "id": {"type": "integer", "description": "0 for the page, or a PANEL id"}},
     browser_scroll, "act", _page_facts(lambda a: f"scroll {a.get('direction', '')}")),
    ("browser_find", "Find where words appear on the page, in view or not, with the ids of the "
     "controls nearest them. Faster than scrolling to look.",
     {"text": {"type": "string"}}, browser_find, "read", None),
    ("browser_tabs", "The run's tabs: 'list' them, 'switch' to or 'close' tab `index` (from list; "
     "0 = this one), or go 'back' a page in this tab.",
     {"action": {"type": "string", "enum": ["list", "switch", "close", "back"]},
      "index": {"type": "integer", "description": "a tab number from list; 0 when not needed"}},
     browser_tabs, "act", _page_facts(lambda a: f"tab {a.get('action', '')}")),
    ("browser_sign_in", "Type the person's saved sign-in into a field of this page: what='user', "
     "'password' or 'code' (a one-time code from their saved generator). You never see it. Works only "
     "when the person ticked sign-ins for this session, in a visible browser, on the saved site's own "
     "page; else it says why and you ask the person. `user`: which one when several are saved, or \"\".",
     {"id": ID, "what": {"type": "string", "enum": ["user", "password", "code"]}, "user": {"type": "string"}},
     browser_sign_in, "act", control_facts),
    ("browser_dialog", "Answer the page's own alert, confirm or prompt box: accept=true is OK, false is "
     "Cancel; `text` is a prompt's answer (empty otherwise).",
     {"accept": {"type": "boolean"}, "text": {"type": "string"}}, browser_dialog, "act", _dialog_facts),
]

for _name_, _desc, _props, _run, _effect, _facts, *_opt in TOOLS:
    register(Tool(name=_name_, description=_desc, parameters=params(_props, *_opt), run=_safe(_name_, _run),
                  toolset="browser", effect=_effect, available=available, facts=facts_unless_stopped(_facts)))
