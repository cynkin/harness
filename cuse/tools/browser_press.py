"""Which control of the page a key or a click at a place presses, for the gate (docs/designs/harness.md, "The gate" 4).

browser_click names its control by id; browser_key and browser_point do not, and pressed "Buy now" without a question
(issue 134). Their facts carry `press`: what control_facts says of that control, so the gate judges the same press in the
same words. The page is asked in the one call that already asks where a password goes (browser._form_question)."""
from __future__ import annotations

from agent.web.page import own_id, script

from .. import judged

# Asked with [places, keys], and FORM_JS and SENT_JS (browser.py), whose answer for the first place or the focused
# element it gives, with `press` added: null when nothing is pressed (a field, plain text, a canvas, a disabled button), or
#   {ids: [[id, guard]], role, label, checked, href, info}   the control: its ids in the last read, the nearest first, and
#                                                            FORM_JS of it; `listed`: only a control if that read lists it
#   {frame: [x, y]}   it is in a frame of another site, whose own (0, 0) is there; {unsure: true}   it cannot be told
#   {submit: info}    Enter in a field that FORM_JS did not see (in a shadow root, or one Tab moves to) sends its form
# `n`: which of the keys presses it. Several places are a drag: it presses what holds them all.
PRESS_JS = script("""(([places, keys], FORM, SENT) => {
  const c = window.__cuse, page = $(document);
  const attr = (x, n) => Element.prototype.getAttribute.call(x, n), tag = x => String($(x).tagName).toLowerCase();
  const type = x => String($(x).type || '').toLowerCase(), whole = x => ['body', 'html'].includes(tag(x));
  const inner = x => { try { return $(x).shadowRoot || x.contentDocument || null; } catch (_) { return null; } };
  const frame = x => ['iframe', 'frame'].includes(tag(x)) && !inner(x);
  let start = null, press = null, out = null;
  if (!places) for (let r = document; r && $(r).activeElement; r = inner(start)) start = $(r).activeElement;
  out = SENT([places ? places[0] : null], places ? null : FORM([null]));
  try {
    const root = x => Node.prototype.getRootNode.call(x), host = x => $(root(x)).nodeType === 11 ? root(x).host : null;
    const around = x => {                   // x and all a click on it goes through
      const all = [];
      for (; x && all.length < 10000; x = $(x).assignedSlot || $(x).parentElement || host(x)) all.push(x);
      return all;
    };
    const ROLE = /^(button|link|checkbox|radio|switch|tab|menuitem|menuitemcheckbox|menuitemradio|option|treeitem)$/;
    // As observe.js names it: a role, 'field', or '' for no control. A button in a text that is edited is still pressed; a
    // link there is only text.
    const kind = x => {
      const t = tag(x), k = type(x), role = attr(x, 'role') || '';
      if (t === 'select' || t === 'textarea') return 'field';
      if (t === 'input') return ['button', 'submit', 'reset', 'image'].includes(k) ? 'button' : ['checkbox', 'radio'].includes(k) ? k : 'field';
      const edited = $(x).isContentEditable, up = $(x).parentElement, inside = edited && up && $(up).isContentEditable;
      if (['textbox', 'searchbox', 'combobox'].includes(role) || (edited && !(inside && (role === 'button' || t === 'button')))) return 'field';
      return ROLE.test(role) ? role : ['button', 'summary'].includes(t) ? 'button' : ['a', 'area'].includes(t) && attr(x, 'href') !== null ? 'link' : '';
    };
    const off = x => $(x).matches(':disabled') || !!$(x).closest('[aria-disabled="true"]');
    const scripted = x => typeof $(x).onclick === 'function' || attr(x, 'onclick') !== null;
    const hand = x => getComputedStyle(x).cursor === 'pointer';
    const item = x => tag(x) === 'th' ? 'sort button' : 'item';
    const hit = p => {                      // [what a press at p lands on, everything around it]
      const e = c && c.hitAt ? c.hitAt(p[0], p[1]) : page.elementFromPoint(p[0], p[1]);
      return e ? [e, around(e)] : [null, []];
    };
    const at = (e, all) => {                // the control there: {on, role, by: the label that stands for it}
      for (const x of all) {
        const k = kind(x), of = !k && tag(x) === 'label' && $(x).control;
        if (k) return k === 'field' || off(x) ? null : {on: x, role: k};
        if (of) return kind(of) === 'field' || !kind(of) || off(of) ? null : {on: of, role: kind(of), by: x};
      }
      if (['canvas', 'object', 'embed'].includes(tag(e))) return null;
      let on = all.find(x => !whole(x) && scripted(x));
      if (!on) for (const x of all) { if (whole(x) || !hand(x)) break; on = x; }
      if (on) return {on, role: item(on)};
      return whole(e) ? null : {on: e, role: 'item', listed: true};
    };
    const own = x => {                      // the control that has the keyboard, when a key presses it
      const k = kind(x);
      return k ? (k === 'field' || off(x) ? null : {on: x, role: k}) : scripted(x) || hand(x) ? {on: x, role: item(x)} : null;
    };
    const squash = s => (s || '').replace(/\\s+/g, ' ').trim();
    const said = x => {
      const el = $(x), r = $(root(x)), pic = el.querySelector('img[alt]:not([alt=""]),svg[aria-label]');
      const by = (attr(x, 'aria-labelledby') || '').split(/\\s+/).filter(Boolean).map(i => r.getElementById && r.getElementById(i)).filter(Boolean);
      return squash(by.map(n => attr(n, 'aria-label') || $(n).innerText).join(' ')) || squash(attr(x, 'aria-label')) ||
        squash([...(el.labels || [])].map(l => $(l).innerText).join(' ')) ||
        squash(['button', 'submit', 'reset'].includes(type(x)) && el.value) || squash(attr(x, 'alt')) || squash(el.innerText) ||
        squash(pic && (attr(pic, 'alt') || attr(pic, 'aria-label'))) || squash(attr(x, 'title'));
    };
    const told = ({on, role, by, listed}, all) => {
      const near = listed ? all.slice(0, 2) : [on, ...(by ? [by] : []), ...all.slice(0, all.indexOf(by || on) + 1)];
      const ticks = ['checkbox', 'radio'].includes(type(on)) ? on.checked : attr(on, 'aria-checked') === null ? null : attr(on, 'aria-checked') === 'true';
      return {ids: c && c.ids && c.guard ? near.filter(x => c.ids.has(x)).map(x => [c.ids.get(x), c.guard(x)]) : [], role, listed: !!listed,
              label: said(on).slice(0, 120) || (ROLE.test(role) ? role : ''), checked: ticks, href: role === 'link' ? $(on).href || '' : '',
              info: FORM([on])};
    };
    const next = (from, step) => {          // what Tab moves to from there, or null: in one plain document only
      if (!from || whole(from) || root(from) !== document) return null;
      const all = [...page.querySelectorAll('*')], modal = page.querySelector('dialog:modal');
      if (all.some(x => $(x).shadowRoot)) return null;
      const scrolls = x => { const s = $(x).scrollHeight > $(x).clientHeight + 1 && $(x).clientHeight && !whole(x) && getComputedStyle(x);
                             return s && ['auto', 'scroll'].includes(s.overflowY); };
      const set = x => all.filter(y => type(y) === 'radio' && y.name === x.name && y.form === x.form);
      const stops = all.filter(x => ($(x).tabIndex >= 0 || (attr(x, 'contenteditable') !== null && $(x).isContentEditable) ||
          (scrolls(x) && !$(x).querySelector('a[href],button,input,select,textarea,[tabindex]'))) &&
        !$(x).matches(':disabled') && $(x).checkVisibility({checkVisibilityCSS: true}) && !$(x).closest('[inert]') && (!modal || modal.contains(x)) &&
        !(type(x) === 'radio' && x.name && x !== from && (x.checked ? set(x).includes(from) : set(x).some(y => y.checked || y === from) || set(x)[0] !== x)));
      const first = stops.filter(x => $(x).tabIndex > 0).sort((a, b) => $(a).tabIndex - $(b).tabIndex);
      const order = [...first, ...stops.filter(x => !($(x).tabIndex > 0))], n = order.indexOf(from);
      const to = n < 0 ? null : order[n + step];
      return to && !['iframe', 'frame'].includes(tag(to)) ? to : null;
    };
    if (places) {
      const [e, all] = hit(places[0]);
      if (e && frame(e)) {
        const r = c && c.rectOf ? c.rectOf(e) : e.getBoundingClientRect(), s = getComputedStyle(e);
        press = {frame: [r.x + e.clientLeft + parseFloat(s.paddingLeft), r.y + e.clientTop + parseFloat(s.paddingTop)]};
      } else if (e) {
        const on = at(e, all);
        const far = p => Math.hypot(p[0] - places[0][0], p[1] - places[0][1]) > 4;       // a slider moved along its track
        if (on && places.slice(1).every(p => hit(p)[1].includes(on.by || on.on) && !(on.role === 'item' && far(p) && !said(on.on))))
          press = told(on, all);
      }
    } else {
      let cur = start, lost = false;
      for (let n = 0; n < keys.length && !press; n++) {
        const k = keys[n], here = cur && !whole(cur), field = here && kind(cur) === 'field';
        if (k === 'enter' || k === 'space') {
          if (lost) press = {unsure: true, n};
          else if (!here) continue;
          else if (field || (k === 'enter' && ['checkbox', 'radio'].includes(kind(cur)) && tag(cur) === 'input')) {
            if (k === 'space' || tag(cur) !== 'input') continue;
            if (cur === page.activeElement && field) continue;                  // FORM_JS has said it
            if ($(cur).form) press = {submit: FORM([cur]), n};
          } else if (frame(cur)) press = {frame: [0, 0], n};
          else {
            const on = own(cur);
            if (on && !(k === 'space' && on.role === 'link')) press = {...told(on, [cur]), n};
          }
        } else if (k === 'tab' || k === 'shift+tab') {
          cur = lost ? null : next(cur, k === 'tab' ? 1 : -1);
          lost = !cur;
        } else if (here && !field && (own(cur) || frame(cur))) lost = true;    // an arrow in a menu, say
      }
    }
  } catch (_) { press = {unsure: true, n: 0}; }
  return {...(out || {}), press};
})""")

UNSURE_KEYS = "the control that other keys moved the keyboard to"
UNSURE_PLACE = "what is at a place that could not be read"


def _unsure(ctx, what: str) -> dict:
    """A press on a control that cannot be told: judged as a button without a name."""
    from . import browser as web
    return {"role": "control", "label": "", "url": (ctx.state.get("browser_seen") or {}).get("url", ""), "leaves_site": False,
            "secret": False, "title": web._title(ctx), "unsure": what}


def _facts(ctx, press: dict, frame: str = "") -> dict:
    """control_facts of the control in PRESS_JS's answer `press`, as the last read has it unless it changed since; {} for
    none. `frame`: the other site's frame that gave the answer."""
    from . import browser as web
    rows = (ctx.state.get("browser_seen") or {}).get("controls") or ()
    info = None if frame else press.get("info")
    for cid, guard in press.get("ids") or ():
        for c in rows:
            if (c.get("frame") or "") == frame and own_id(c) == cid and c.get("kind") in ("click", "point") and c.get("guard") == guard:
                out = web.control_facts({"id": c["id"]}, ctx, known=info or {})
                if "checked" in out and isinstance(press.get("checked"), bool):
                    out["checked"] = press["checked"]           # now, not at the last read
                return out
    if press.get("listed"):
        return {}
    page_url, href = (ctx.state.get("browser_seen") or {}).get("url", ""), str(press.get("href") or "")
    out = {"role": str(press["role"]), "label": web.render.clean(press.get("label") or ""), "url": href or page_url,
           "leaves_site": web._leaves(href, page_url), "secret": False, "title": web._title(ctx)}
    if out["label"] == out["role"]:                 # as in control_facts
        out["unnamed"] = True
    if isinstance(press.get("checked"), bool):
        out["checked"] = press["checked"]
    if (info or {}).get("submitter"):
        out.update(submits=True, form=web._form_words(info, ctx, None))
    return out


def rest(keys: list[str], at: int, field: bool = False, lines: bool = False) -> str:
    """The keys after keys[at] when an Enter or Space among them presses or sends something too, else "". `field`: that key
    was pressed in a text field, where Space types until a Tab leaves it. `lines`: in one of several lines, where Enter after
    Enter is the same submit again."""
    left = not field
    for k in keys[at + 1:]:
        left = left or k in ("tab", "shift+tab")
        if k == "enter" and (left or not lines) or left and k == "space":
            return judged.keys(keys[at + 1:])
    return ""


def by_keys(ctx, info: dict | None, keys: list[str]) -> dict:
    """What `keys` press, from the page's answer: {"press": facts}, {"submit": FORM_JS's answer for the field}, or {}. Presses
    after the first are named in it (`then`): where the keyboard is by then is not known."""
    from . import browser as web
    page, press = ctx.state.get("browser"), (info or {}).get("press")
    if page is None or (info is not None and not press):
        return {}
    at = next((n for n, k in enumerate(keys) if k.split("+")[-1] in ("enter", "space")), 0)
    rows = (ctx.state.get("browser_seen") or {}).get("controls") or ()
    focused = [c for c in rows if c.get("focused")]
    unsure = _unsure(ctx, f"{UNSURE_KEYS} (keys: {judged.keys(keys)})")
    if info is None:                                # the page cannot be asked: the control the last read saw with the keyboard
        c = next((c for c in focused if not c.get("frame")), None)
        if c is None or c.get("kind") in ("fill", "select") or (c.get("role") == "link" and keys[at].endswith("space")):
            return {}
        out = unsure if at else web.control_facts({"id": c["id"]}, ctx, known={})
    else:
        at = int(press.get("n") or 0)
        if press.get("submit"):
            return {"submit": press["submit"], "then": rest(keys, at, True)}
        if press.get("frame"):
            inside = [c for c in focused if c.get("frame")]
            if len(inside) == 1 and inside[0].get("kind") in ("fill", "select"):
                return {}
            out = web.control_facts({"id": inside[0]["id"]}, ctx, known={}) if len(inside) == 1 else unsure
        else:
            out = unsure if press.get("unsure") else _facts(ctx, press)
    if out and not out.get("unsure") and (then := rest(keys, at)):
        out["then"] = then
    return {"press": out} if out else {}


def at_places(ctx, info: dict | None, places: list) -> dict:
    """The facts of the control that a click at `places` (one, or both ends of a drag) presses, {} for none. A frame of
    another site is asked by itself, only when the place is in one."""
    from . import browser as web
    if info is None:
        return _unsure(ctx, UNSURE_PLACE)
    press = info.get("press")
    if not press:
        return {}
    if press.get("unsure"):
        return _unsure(ctx, UNSURE_PLACE)
    if not press.get("frame"):
        return _facts(ctx, press)
    page, (x, y) = ctx.state["browser"], press["frame"]
    for frame in dict.fromkeys(c["frame"] for c in (ctx.state.get("browser_seen") or {}).get("controls") or () if c.get("frame")):
        try:
            ox, oy = page._frame_origin(frame)
            if abs(ox - x) > 2 or abs(oy - y) > 2:
                continue
            inside = page.frame_evaluate(frame, web._form_question([[a - ox, b - oy] for a, b in places]))["press"]
        except Exception:  # noqa: BLE001
            continue
        if not inside:
            return {}
        if not inside.get("frame") and not inside.get("unsure"):
            return _facts(ctx, inside, frame)
        break
    return _unsure(ctx, UNSURE_PLACE)
