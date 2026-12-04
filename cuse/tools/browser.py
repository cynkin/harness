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
import json
import re
import urllib.parse

from agent import effects, timing
from agent.web.page import Page, PageChanged, cdp_key, fingerprint

from ..types import Context, Tool, ToolResult
from . import browser_render as render
from .. import held
from .registry import params, register

SECRET_LABEL = re.compile(r"password|passcode|one[- ]time|\botp\b|\bcvv\b|\bcvc\b|card number|"
                          r"security code", re.I)
KEY_NAMES = {"escape": "esc", "return": "enter", "control": "ctrl", "del": "delete",
             "arrowdown": "down", "arrowup": "up", "arrowleft": "left", "arrowright": "right",
             "pgup": "pageup", "pgdn": "pagedown", "spacebar": "space", " ": "space"}

# Page text from the top of the view down (browser_read text), or only what is
# in view (a `both` read). observe.js keeps only the text in view, and a reader
# wants the rest of the article; it also counts text scrolled off to the side
# (a header's 230 clipped links), which a person does not see.
TEXT_JS = """(([limit, viewOnly]) => {
  const squash = s => (s || '').replace(/\\s+/g, ' ').trim();
  const blockOf = n => { let e = n.parentElement;
    while (e && e !== document.body && getComputedStyle(e).display.startsWith('inline')) e = e.parentElement;
    return e; };
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), range = document.createRange();
  const out = []; let last = null, size = 0, total = 0;
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const p = n.parentElement, t = squash(n.textContent);
    if (!t || !p || p.closest('script,style,noscript,template') ||
        !p.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) continue;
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
})"""

# Where a phrase is (browser_find): up to five places, each with the control
# that holds it or the two nearest it, among the ids the last read gave.
FIND_JS = """(([want, ids]) => {
  const c = window.__cuse, low = want.toLowerCase(), hits = [];
  const els = ids.map(i => [i, c && c.nodes.get(i)]).filter(([, e]) => e && e.isConnected);
  const mid = r => [r.x + r.width / 2, r.y + r.height / 2];
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let count = 0;
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const p = n.parentElement;
    if (!p || p.closest('script,style,noscript,template') || !n.data.toLowerCase().includes(low)) continue;
    const r = p.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    count++;
    if (hits.length >= 5) continue;
    let b = p;
    while (b.parentElement && b !== document.body && (b.innerText || '').length < want.length + 80) b = b.parentElement;
    const t = (b.innerText || n.data).replace(/\\s+/g, ' ').trim(), at = t.toLowerCase().indexOf(low);
    const snip = at < 0 ? n.data.trim().slice(0, 160) : t.slice(Math.max(0, at - 70), at + want.length + 70);
    const own = (els.filter(([, e]) => e.contains(p)).pop() || [null])[0];
    const [x, y] = mid(r);
    const near = els.filter(([i]) => i !== own).map(([i, e]) => {
      const [a, b2] = mid(e.getBoundingClientRect()); return [Math.hypot(a - x, b2 - y), i]; })
      .sort((a, b) => a[0] - b[0]).slice(0, 2).map(([, i]) => i);
    hits.push({snip, own, near, where: r.bottom <= 0 ? 'above' : r.top >= innerHeight ? 'below' : 'in view'});
  }
  return {count, hits};
})"""


# What a control (by id; the focused element when id is null) would submit, for the gate:
# whether it is a text field, whether it is its form's submit button, and the form's own
# submit button label, where the form sends to, its name and whether it calls itself a search.
FORM_JS = """(([id]) => {
  const c = window.__cuse, e = id === null ? document.activeElement : c && c.nodes.get(id);
  if (!e || e === document.body || e === document.documentElement) return null;
  const tag = e.tagName.toLowerCase(), type = (e.type || '').toLowerCase();
  const name = x => x ? (x.getAttribute('aria-label') || x.innerText || x.value || x.title || x.alt || '')
    .replace(/\\s+/g, ' ').trim().slice(0, 80) : '';
  const field = e.isContentEditable || tag === 'textarea' || (tag === 'input' &&
    !['button', 'submit', 'reset', 'image', 'checkbox', 'radio', 'file', 'range', 'color', 'hidden'].includes(type));
  const form = e.form || e.closest('form');
  const submitter = !!form && ['submit', 'image'].includes(type) && ['button', 'input'].includes(tag);
  const out = {field, submitter, label: name(e), role: e.getAttribute('role') || (field ? 'textbox' : tag)};
  if (!form) return out;
  const button = submitter ? e : [...form.elements].find(x => ['submit', 'image'].includes((x.type || '').toLowerCase()));
  let host = '';
  try { host = new URL(form.action || location.href, location.href).host; } catch (_) {}
  out.form = {button: name(button), host, name: form.getAttribute('aria-label') || form.getAttribute('name') || '',
              search: form.getAttribute('role') === 'search' || !!form.querySelector('input[type=search]')};
  return out;
})"""


def available() -> bool:
    """A Chrome this machine can start or reach."""
    from agent import browser as chrome
    return chrome.find("chrome") is not None


# ------------------------------------------------------------------ the link

def _open_link(ctx: Context, url: str) -> Page:
    """The run's one browser tab, opened at `url` the way cuse.toml says."""
    use = ((ctx.config.browser if ctx.config else None) or {}).get("use", "own")
    front = getattr(ctx, "depth", 0) == 0      # a sub-agent's tab opens behind, not over the person's work
    if use == "headless":
        from agent import browser as chrome
        from agent.web import hidden
        stack = contextlib.ExitStack()
        cdp = stack.enter_context(hidden.browser(chrome.find("chrome")))
        ctx.state["browser_stop"] = stack.close
        atexit.register(stack.close)                # never a headless Chrome left behind
        page = Page(cdp, url, visible=False)
        _register_pane(ctx, page)                   # browser-pane.md: a hidden tab may be shown in the app
    elif use == "everyday":
        from agent.web import everyday
        page = _everyday_page(ctx, url, front)
    else:
        from agent import browser as chrome
        from agent.web.cdp import CDP
        try:
            ws = chrome.start()
        except SystemExit as e:                     # agent.browser says so with SystemExit
            raise RuntimeError(str(e)) from None
        page = Page(CDP(ws), url, visible=front)
    if use != "headless" and hasattr(page, "set_pointer"):
        with contextlib.suppress(Exception):                # display only: never in the way of the run
            page.set_pointer(pointer_mode(ctx))
    ctx.state["browser"] = page
    ctx.state["browser_opened"] = getattr(page, "opened", [])   # the tab ids this run opened: all it closes
    return page


EVERYDAY_NONE = ("your Chrome lets cuse in neither way: tick 'Allow remote debugging' at "
                 "chrome://inspect/#remote-debugging (your consent, until Chrome restarts), or load cuse's "
                 "extension. Until then work the Chrome window by app_* or screen_* (UI Automation and sight), "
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
    from agent.web import everyday
    cdp = everyday.connect("chrome")
    if cdp is not None:
        ctx.state["browser_route"] = "cdp"
        return Page(cdp, url, visible=front, shared=True)     # the person's tabs are never ours to close
    link = _extension_link()
    if link is not None:
        from agent.web.tab import Tab
        ctx.state["browser_route"] = "extension"
        return ExtensionPage(Tab.open(link, url))
    ctx.state["browser_route"] = "uia"
    raise RuntimeError(EVERYDAY_NONE)


def _extension_link():
    from agent import config as aconfig
    try:
        from agent.web import bridge
        return bridge.link("chrome", wait=getattr(aconfig, "BRIDGE_WAIT", 2.0))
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
    box = ctx.state.get("pane_box")
    if isinstance(box, dict) and box.get("page") is page:
        box.pop("page", None)                       # the browser pane stops showing it
    if page is not None:
        with contextlib.suppress(Exception):
            page.close()
    stop = ctx.state.pop("browser_stop", None)
    ctx.state.pop("browser_isolated", None)
    if stop:
        with contextlib.suppress(Exception):
            stop()


def _follow_pane(ctx: Context, page) -> None:
    """research-pane.md 5: after a take-over the person left another tab shown; the run works
    there from its next browser call. Done here, on the run's own thread and connection."""
    box = ctx.state.get("pane_box")
    if not isinstance(box, dict) or box.get("page") is not page or not box.get("switch_to"):
        return
    target = box.pop("switch_to")
    box.pop("view", None)
    if target == getattr(page, "target", None):
        return
    with contextlib.suppress(Exception):
        if target in page._page_targets():
            page._attach(target, own=True)
            page.tabs |= page._page_targets()
            page.settle()


def _page(ctx: Context) -> Page | None:
    page = ctx.state.get("browser")
    if page is not None:
        _follow_pane(ctx, page)
    if page is not None and not ctx.state.get("surface_read"):
        ctx.state["surface_read"] = lambda: _fresh_read(ctx)
    return page


def _fresh_read(ctx: Context) -> str:
    """For the verifier: the page as it is now, controls and capped text."""
    page = ctx.state.get("browser")
    if page is None:
        return "(no browser page is open)"
    return _full(page, page.observe())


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
    try:
        page.navigate("about:blank")
    except Exception:
        pass
    ctx.state.pop("browser_seen", None)
    return ToolResult(f"The page went on to {site}, which is on [sites] blocked in policy.toml: it was left "
                      "at once and is not shown.", ok=False)


def _look(ctx: Context, page: Page) -> dict:
    """Read the page and keep the read: the ids the next action is checked against."""
    state = page.observe()
    ctx.state["browser_seen"] = state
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
    for c in seen.get("controls") or ():
        if str(c["id"]) == str(cid) and c.get("kind") != "point":
            return c, ""
    return None, f"There is no control {cid} in the last read: call browser_read and use an id it lists."


def _safe(name: str, run):
    """Any failure of the layer becomes one line the model can act on, never a traceback."""
    def wrapped(args: dict, ctx: Context) -> ToolResult:
        _point_step(name, args, ctx)
        try:
            return run(args, ctx)
        except PageChanged as e:
            return ToolResult(f"{name}: the page was busy changing ({e}). Call browser_read and try again.",
                              ok=False)
        except Exception as e:
            cause = (str(e).strip().splitlines() or [""])[0][:200]
            return ToolResult(f"{name} failed: {type(e).__name__}: {cause}", ok=False)
    return wrapped


# ------------------------------------------------------------- after an action

REFUSED = {
    "gone": "control {id} changed since you read the page; call browser_read",
    "changed": "control {id} changed since you read the page; call browser_read",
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
    """Run one input. PageChanged is retried once after the page settles,
    unless the page did change meanwhile: then the input went through."""
    before = ctx.state.get("browser_seen")
    try:
        return act()
    except PageChanged:
        if page.dialog():
            return True, {"dialog": page.dialog().get("message", "")}
        page.settle()
        if _sign(page.observe()) != _sign(before):
            return True, {}
        return act()


QUICK = {"quiet": 0.05, "cap": 0.4}     # a fill or select inside a plan or list (bridge.md 3)


def _report(ctx: Context, page: Page, before: dict, did: str, extra: list[str] = (),
            scrolled: bool = False, quick: bool = False) -> ToolResult:
    """What an action did: took effect or not, what changed, a dialog or a new
    tab, and the controls that are new. The whole page only after moving to a new one."""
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
    changed = new_tab or _sign(after) != _sign(before)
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
        out.append("Try another control, or browser_read to see what the page wants first.")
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
    if not new:
        return []
    out = ["NOW IN VIEW" if scrolled else "NEW CONTROLS"]
    out += [render.line(c) for c in new[:render.NEW_SHOWN]]
    if len(new) > render.NEW_SHOWN:
        out.append(f"... and {len(new) - render.NEW_SHOWN} more: browser_read")
    return out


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
    return _report(ctx, page, before, did, extra, quick=quick)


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
    from agent import browser as chrome
    from agent.web import hidden
    if ctx.state.get("browser") is not None:
        close(ctx)                  # the run's own tabs only; then the isolated one is the run's
    stack = contextlib.ExitStack()
    try:
        cdp = stack.enter_context(hidden.isolated(chrome.find("chrome")))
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
    return _act_on(args, ctx, check, lambda page, c: page.act(c),
                   lambda c, d: (f"clicked {_name(c)}",
                                 ["It is a field: it has the focus now, and browser_fill types into it."]
                                 if c["kind"] == "fill" else []))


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
        ok, detail = page.act(c, text=held.typed(text, ctx))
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
            extra = [f"The field holds {render.quote(now, 120)} now."]
        else:
            extra = [f"The field holds {render.quote(now, 120)}, not what was typed: it cut or changed "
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
             and text not in secret
             and c.get("role") in ("textbox", "searchbox") and hasattr(page, "fill_many")]
    filled = set()
    if len(quick) > 1:
        try:
            for (c, text), (ok, detail) in zip(quick, page.fill_many(quick)):
                if ok:
                    filled.add(c["id"])
        except PageChanged:
            filled = set()
    for c, text in todo:
        if c["id"] in filled:
            done.append(_name(c))
            continue
        ok, detail = _perform(ctx, page, lambda c=c, text=text: page.act(c, text=text))
        if not ok:
            r = _refused(c, detail, before)
            r.text += (f" (filled before it: {', '.join(done)})" if done else "")
            return r
        now = detail.get("value")
        if _secret(c) or text in secret or now is None or effects.kept(text, now):
            done.append(_name(c))
        else:
            done.append(f"{_name(c)} (holds {render.quote(now, 60)}, not what was typed)")
    return _report(ctx, page, before, f"filled {len(done)} fields", ["- " + d for d in done], quick=True)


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
    for k in keys:
        try:
            page.shortcut(k)
        except PageChanged:
            if page.dialog():
                break
        page.settle(quiet=0.1, cap=0.8)
    return _report(ctx, page, before, "pressed " + " ".join(keys))


def browser_scroll(args: dict, ctx: Context) -> ToolResult:
    page = _page(ctx)
    if page is None:
        return _no_page()
    if (r := _dialog_open(page)):
        return r
    way = args["direction"]
    if way not in ("up", "down"):
        return ToolResult("direction must be up or down", ok=False, changed=False)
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


def _form_info(ctx: Context, cid) -> dict | None:
    """FORM_JS on the page for control `cid` (None: the focused element), or None when the
    page cannot say (no page, a cross-origin frame, a busy page)."""
    page = ctx.state.get("browser")
    if page is None:
        return None
    try:
        if page.dialog():
            return None
        return page.evaluate(f"({FORM_JS})({json.dumps([cid])})") or None
    except Exception:
        return None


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


def control_facts(args: dict, ctx: Context) -> dict:
    """What the gate needs about the control a call acts on, from the last read; for a fill with
    submit, or a click on a form's submit button, also what it submits."""
    seen = ctx.state.get("browser_seen") or {}
    page_url = seen.get("url", "")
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
    if "checked" in c and c.get("kind") != "fill":
        out["checked"] = bool(c["checked"])        # so a click is judged as turning it on or off
    filling = "text" in args
    if (filling and args.get("submit")) or (not filling and c.get("kind") == "click"):
        info = None if c.get("frame") else _form_info(ctx, c["id"])
        if filling or (info or {}).get("submitter"):
            out.update(submits=True, form=_form_words(info, ctx, c["id"]))
    return out


def _page_facts(label_of):
    def facts(args: dict, ctx: Context) -> dict:
        seen = ctx.state.get("browser_seen") or {}
        return {"role": "", "label": label_of(args), "url": seen.get("url", ""),
                "leaves_site": False, "secret": False}
    return facts


def _key_facts(args: dict, ctx: Context) -> dict:
    """browser_key: Enter (alone or with a modifier) while a text field has the focus can send
    what the field holds, a form or a chat message, so it is reported as a submit."""
    out = _page_facts(lambda a: str(a.get("keys", "")))(args, ctx)
    try:
        keys = _keys(str(args.get("keys") or ""))
    except (ValueError, KeyError):
        return out                                  # the tool refuses it anyway
    if not any(k.split("+")[-1] == "enter" for k in keys):
        return out
    info = _form_info(ctx, None)
    if not info or not info.get("field"):
        return out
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
    ("browser_key", "Press keys on the page, e.g. 'Escape', 'Enter', 'ArrowDown ArrowDown Enter', "
     "'ctrl+a'. Goes to the control that has the focus.",
     {"keys": {"type": "string"}}, browser_key, "act", _key_facts),
    ("browser_scroll", "Scroll the page (id 0) or a panel that scrolls on its own (its PANEL id) up or "
     "down by most of a screen.",
     {"direction": {"type": "string", "enum": ["up", "down"]},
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
                  toolset="browser", effect=_effect, available=available, facts=_facts))
