// Generated from agent/web/page.py and observe.js by `python -m agent.web.tab`.
// Do not edit: a test fails when this falls behind them.
globalThis.__cuseRun = {
  "observe": (($) => (() => (
// One read of the page, in one call: every control a person could use, its
// current value, where it is, and whether something is in front of it.
//
// Ideas from JEV's snapshot (stable per-node ids, values in the table, one
// atomic read); written for cuse, with three things JEV leaves out:
//   * covered: a control behind an overlay is reported as covered, and by what,
//     rather than offered and then refused at input time
//   * where: controls above or below the fold are listed, not dropped
//   * date and time inputs are fields
(() => {
  // $(e).member, never e.member, for whatever may be a form or a document: page.py, MEMBERS.
  const page = $(document), body = page.body;
  if (!body) return null;
  const c = window.__cuse ||= {ids: new WeakMap(), nodes: new Map(), next: 1, mutations: 0};
  if (!c.watching) {
    new MutationObserver(() => { c.mutations++; }).observe(document, {
      subtree: true, childList: true, attributes: true, characterData: true});
    c.watching = true;
  }
  const idOf = e => {
    if (!c.ids.has(e)) c.ids.set(e, c.next++);
    const id = c.ids.get(e);
    c.nodes.set(id, e);
    return id;
  };
  for (const [id, e] of c.nodes) if (!$(e).isConnected) c.nodes.delete(id);

  // Every part of the page a person sees: the document, each open shadow root
  // (web components: a design system's buttons live in one), and each iframe
  // of the same origin (an embedded form, a payment step, an editor). What a
  // cross-origin iframe holds is out of a page script's reach, as it is for
  // any script the page runs.
  const roots = [];
  const addRoot = root => {
    roots.push(root);
    for (const e of $(root).querySelectorAll('*')) {
      const {shadowRoot, tagName} = $(e);
      if (shadowRoot) addRoot(shadowRoot);
      if (tagName === 'IFRAME' || tagName === 'FRAME') {
        let doc = null;
        try { doc = e.contentDocument; } catch (_) {}
        if (doc && $(doc).body) addRoot(doc);
      }
    }
  };
  addRoot(document);
  // Where e is in the top page's coordinates: an iframe's own are offset by
  // the iframe's place in its parent, all the way up.
  c.rectOf = e => {
    const r = $(e).getBoundingClientRect();
    let x = r.x, y = r.y;
    for (let w = $($(e).ownerDocument).defaultView; w && w !== window && w.frameElement; w = w.parent) {
      const f = w.frameElement, fr = f.getBoundingClientRect();
      x += fr.x + f.clientLeft; y += fr.y + f.clientTop;
    }
    return {x, y, width: r.width, height: r.height};
  };
  // What a click at the top page's (x, y) lands on: through shadow roots and
  // same-origin iframes, to the element that would take it.
  c.hitAt = (x, y) => {
    let hit = page.elementFromPoint(x, y);
    for (let i = 0; hit && i < 20; i++) {
      let inner = null;
      if ($(hit).shadowRoot) inner = $(hit).shadowRoot.elementFromPoint(x, y);
      else if ($(hit).tagName === 'IFRAME' || $(hit).tagName === 'FRAME') {
        let doc = null;
        try { doc = hit.contentDocument; } catch (_) {}
        if (doc) {
          const fr = hit.getBoundingClientRect();
          x -= fr.x + hit.clientLeft; y -= fr.y + hit.clientTop;
          inner = $(doc).elementFromPoint(x, y);
        }
      }
      if (!inner || inner === hit) break;
      hit = inner;
    }
    return hit;
  };
  // Whether `hit` is e or inside it, across shadow boundaries and out of
  // same-origin iframes: a hit in a frame's page is a hit on the frame
  // (Bing Images' preview is one; it read as covered by itself, 30 Sept).
  const within = (e, hit) => {
    for (let n = hit, m; n; n = m.parentNode || m.host ||
         (m.nodeType === 9 && m.defaultView && m.defaultView.frameElement) || null) {
      if (n === e) return true;
      m = $(n);
    }
    return false;
  };

  const squash = s => (s || '').replace(/\s+/g, ' ').trim();
  // The browser pointer cuse draws over a visible page (pointer.js) is never part of it:
  // its host is aria-hidden, childless in the page's DOM, and skipped here by name too.
  const visible = {checkOpacity: true, checkVisibilityCSS: true};
  const shown = e => {
    const el = $(e);
    return !el.closest('[aria-hidden="true"],[inert],cuse-pointer[data-cuse-pointer]') && el.checkVisibility(visible);
  };
  // Text a person sees, though hidden from screen readers: a shop draws its
  // price aria-hidden beside a copy for screen readers at opacity 0, and both
  // were dropped (amazon.in, 8 Oct: "M.R.P: (5% off)" with no number).
  const drawn = e => { const el = $(e); return !el.closest('[inert]') && el.checkVisibility(visible); };
  const name = (e, seen = new Set()) => {
    if (!e || seen.has(e)) return '';
    seen.add(e);
    const el = $(e), root = $(el.getRootNode()), byId = root.getElementById ? root : page;
    const by = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
      .map(id => name(byId.getElementById(id), seen)).filter(Boolean).join(' ');
    if (by) return squash(by);
    if (el.getAttribute('aria-label')) return squash(el.getAttribute('aria-label'));
    const labels = [...(el.labels || [])].map(l => squash(l.innerText)).filter(Boolean).join(' ');
    if (labels) return labels;
    if (['button', 'submit', 'reset'].includes(el.type) && el.value) return squash(el.value);
    if (el.getAttribute('alt')) return squash(el.getAttribute('alt'));
    if (!['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName)) {
      const text = squash(el.innerText);
      if (text) return text.slice(0, 120);
      // A link or button that is only a picture (an image search's results):
      // named by the picture's own words, not "link" three times over.
      const img = el.querySelector('img[alt]:not([alt=""]),svg[aria-label]');
      if (img) return squash(img.getAttribute('alt') || img.getAttribute('aria-label')).slice(0, 120);
    }
    return squash(el.getAttribute('title') || el.getAttribute('placeholder') || '');
  };

  // Fields take typed text. Passwords are left out entirely: the agent never
  // types one (loop.PRIVATE_FIELD), so offering it would only invite a refusal.
  const TEXT = ['text', 'email', 'url', 'tel', 'search', 'number'];
  const DATES = {date: 'YYYY-MM-DD', time: 'HH:MM', 'datetime-local': 'YYYY-MM-DDTHH:MM',
                 month: 'YYYY-MM', week: 'YYYY-Www'};
  const STILL_WRITING = /^stop (generating|streaming|responding|response|answering)\b/i;
  const CLICK_ROLES = ['button', 'link', 'checkbox', 'radio', 'switch', 'tab', 'menuitem',
    'menuitemcheckbox', 'menuitemradio', 'option', 'treeitem'];
  const kindOf = e => {
    const el = $(e), role = el.getAttribute('role');
    if (el.tagName === 'SELECT') return ['select', 'dropdown'];
    if (el.tagName === 'TEXTAREA' || el.isContentEditable) return ['fill', 'textbox'];
    if (el.tagName === 'INPUT') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      if (TEXT.includes(t)) return ['fill', role === 'combobox' ? 'combobox' : t === 'search' ? 'searchbox' : 'textbox'];
      if (t in DATES) return ['fill', t];
      // A slider takes a number, set through the DOM as a date is.
      if (t === 'range') return ['fill', 'slider'];
      if (t === 'checkbox' || t === 'radio') return ['click', t];
      if (['button', 'submit', 'reset', 'image'].includes(t)) return ['click', 'button'];
      // Filled only when the goal says to sign in (agent/passwords.py).
      if (t === 'password') return ['fill', 'password'];
      return null;                                  // file, hidden, range, color
    }
    if (['textbox', 'searchbox', 'combobox'].includes(role)) return ['fill', role];
    if (CLICK_ROLES.includes(role)) return ['click', role];
    if (el.tagName === 'BUTTON' || el.tagName === 'SUMMARY') return ['click', 'button'];
    if (el.tagName === 'A' && el.hasAttribute('href')) return ['click', 'link'];
    return null;
  };

  // What is in front of the page: the name of the dialog, pop-up or list a hit
  // landed on. A bare backdrop has no name of its own, so the visible dialog
  // it belongs to is named instead.
  const dialogs = [...page.querySelectorAll(
      'dialog[open],[role="dialog"],[role="alertdialog"],[aria-modal="true"]')].filter(shown);
  const coverName = hit => {
    const box = $(hit).closest('dialog,[role="dialog"],[role="alertdialog"],[role="listbox"],' +
                            '[role="menu"],[aria-modal="true"]');
    if (box) return name(box) || $(box).getAttribute('role') || 'a dialog';
    for (let e = hit; e && e !== page.body; e = $(e).parentElement) {
      if (getComputedStyle(e).position === 'fixed') {
        // A backdrop holding the dialog: the dialog's name, not its text.
        const inner = $(e).querySelector('dialog,[role="dialog"],[role="alertdialog"],[aria-modal="true"]');
        const own = $(e).getAttribute('aria-label') || (inner && name(inner)) ||
          (!dialogs.length && squash($(e).innerText).slice(0, 60));
        if (own) return own;
        break;
      }
    }
    return dialogs.length ? (name(dialogs[0]) || 'a dialog') : 'something in front of it';
  };
  // Did a hit at (x, y) reach e? A click on a checkbox's own label reaches it.
  const reaches = (e, x, y) => {
    const hit = c.hitAt(x, y);
    if (!hit) return [false, null];
    if (within(e, hit)) return [true, null];
    const label = $(hit).closest('label');
    if (label && (label.control === e || label.contains(e))) return [true, null];
    // The control's own drawing: a page draws its button over a native select
    // it keeps for screen readers (amazon.in's "Sort by", 8 Oct), and hides the
    // drawing from them. Within a few levels of the control, it is the control.
    const drawing = $(hit).closest('[aria-hidden="true"]');
    if (drawing) {
      let box = $(e).parentElement;
      for (let n = 0; box && n < 3; n++, box = $(box).parentElement)
        if ($(box).contains(drawing)) return [true, null];
    }
    return [false, hit];
  };
  // browser-use's paint order, by sampling: a control is covered only when
  // nothing of it can be hit. Its centre first, then four points around it; a
  // button with a badge over its middle is still a button. [ok, hit, at]:
  // `at`, where it can be hit, as fractions of its box.
  const AT = [[0.5, 0.5], [0.25, 0.5], [0.75, 0.5], [0.5, 0.25], [0.5, 0.75]];
  const reachable = (e, r) => {
    let first = null;
    for (const at of AT) {
      const x = r.x + r.width * at[0], y = r.y + r.height * at[1];
      if (y < 0 || y >= innerHeight || x < 0 || x >= innerWidth) continue;
      const [ok, hit] = reaches(e, x, y);
      if (ok) return [true, null, at];
      first = first || hit;
    }
    return [false, first, null];
  };
  c.shown = shown;
  c.reaches = reaches;
  c.reachable = reachable;
  c.coverName = coverName;
  c.guard = e => {
    const el = $(e);
    return el && el.isConnected ? JSON.stringify([
      name(e), el.type === 'password' ? (el.value || '').length : el.value ?? null, el.checked ?? null, el.selectedIndex ?? null,
      el.matches(':disabled'), shown(e)]) : null;
  };

  // How a control looks, as a short hash: its classes, its own style and the
  // colours a page changes to answer a click (an outline turned green, a box
  // turned blue). Not for Jev; in the fingerprint, so a click that only
  // recolours reads as a change, not as "did nothing". And whether it has
  // the keyboard's focus, which Tab moves.
  const deepActive = () => {
    let a = page.activeElement;
    while (a && $(a).shadowRoot && $(a).shadowRoot.activeElement) a = $(a).shadowRoot.activeElement;
    return a;
  };
  const active = deepActive();
  const look = e => {
    const s = getComputedStyle(e), el = $(e);
    const text = [el.className && el.className.baseVal === undefined ? el.className : '', el.style.cssText,
                  s.outlineStyle, s.outlineColor, s.backgroundColor, s.borderColor, s.color].join('|');
    let h = 0;
    for (let i = 0; i < text.length; i++) h = (h * 31 + text.charCodeAt(i)) | 0;
    const out = {look: (h >>> 0).toString(36)};
    if (e === active) out.focused = true;
    return out;
  };
  const painted = s => s.backgroundColor !== 'rgba(0, 0, 0, 0)' && s.backgroundColor !== 'transparent';
  const boxed = e => {
    const el = $(e), r = el.getBoundingClientRect();
    if (r.width < 30 || r.height < 20 || r.width > innerWidth * 0.6 || r.height > 400) return false;
    const text = squash(el.innerText || '');
    if (text.length < 2 || text.length > 40 || el.querySelector(selector)) return false;
    if ([...el.children].some(ch => getComputedStyle(ch).display === 'block')) return false;
    const s = getComputedStyle(e), p = el.parentElement && getComputedStyle(el.parentElement);
    const bordered = parseFloat(s.borderTopWidth) > 0 && s.borderTopStyle !== 'none';
    return bordered || (painted(s) && (!p || s.backgroundColor !== p.backgroundColor));
  };

  const controls = [];
  // How far each control is from the view, in pixels (0 in view): the cap keeps
  // the nearest, never the first in the page's source.
  const away = new Map(), gap = y => y < 0 ? -y : y >= innerHeight ? y - innerHeight : 0;
  const selector = 'a[href],button,input,textarea,select,summary,[contenteditable="true"],' +
    '[role="textbox"],[role="searchbox"],[role="combobox"],' +
    CLICK_ROLES.map(r => `[role="${r}"]`).join(',');
  for (let e of roots.flatMap(root => [...$(root).querySelectorAll(selector)])) {
    const kind = kindOf(e);
    if (!kind) continue;
    // A styled checkbox or radio: the real input is hidden, its <label> is what
    // a person sees and clicks, and a click there ticks it. booking.com's
    // filters are all like this, and none reached Jev.
    let box = null;
    if (!shown(e) && ['checkbox', 'radio'].includes($(e).type)) {
      const label = [...($(e).labels || [])].find(shown) || $(e).closest('label');
      if (label && shown(label)) { box = e; e = label; }
    }
    if (!shown(e) || $(box || e).matches(':disabled') || $(e).closest('[aria-disabled="true"]')) continue;
    if (kind[0] === 'fill' && ($(e).readOnly || $(e).getAttribute('aria-readonly') === 'true')) continue;
    const r = c.rectOf(e), el = $(e);
    if (r.width <= 0 || r.height <= 0) continue;
    const x = r.x + r.width / 2, y = r.y + r.height / 2;
    if (x < 0 || x >= innerWidth) continue;         // off to the side: not reachable by scrolling down
    const where = y < 0 ? 'above' : y >= innerHeight ? 'below' : 'in view';
    const control = {id: idOf(e), kind: kind[0], role: kind[1], label: name(e) || kind[1], where,
                     guard: c.guard(e)};
    // typesafe's browser backend: what a field's autocomplete says it holds.
    // A card's details, a password or a one-time code is the person's to type.
    const auto = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (kind[1] === 'password' || (kind[0] === 'fill' && /password/.test(auto)))
      control.secret = 'a password';
    else if (kind[0] === 'fill' && /\bcc-|one-time-code/.test(auto))
      control.secret = /\bcc-/.test(auto) ? 'card details' : 'a one-time code';
    if (where === 'in view') {
      const [ok, hit, at] = reachable(e, r);
      if (!ok) control.covered_by = hit ? coverName(hit) : 'something in front of it';
      else if (at[0] !== 0.5 || at[1] !== 0.5) control.at = at;
    }
    // Part of something laid over the page: what the engine may dismiss.
    const layer = el.closest('dialog,[role="dialog"],[role="alertdialog"],[role="listbox"],' +
                            '[role="menu"],[aria-modal="true"]');
    if (layer) control.inside = coverName(e);
    else for (let p = e; p && p !== body; p = $(p).parentElement)
      if (getComputedStyle(p).position === 'fixed') { control.inside = coverName(e); break; }
    if (kind[0] === 'fill') {
      // A password never leaves the page: whether the box holds one, as a placeholder.
      control.value = el.type === 'password' ? (el.value ? '<your password>' : '')
        : el.isContentEditable ? squash(el.innerText) : String(el.value ?? '');
      if (DATES[kind[1]]) control.format = DATES[kind[1]];
      if (kind[1] === 'slider')
        control.format = `a number from ${el.min || 0} to ${el.max || 100}` +
          (el.step && el.step !== '1' && el.step !== 'any' ? ` in steps of ${el.step}` : '');
    } else if (kind[0] === 'select') {
      control.value = [...e.selectedOptions].map(o => squash(o.label)).join(', ');
      control.options = [...e.options].filter(o => !o.disabled && !o.closest('optgroup[disabled]'))
        .map(o => ({label: squash(o.label), value: o.value}));
    }
    if (box) control.checked = $(box).checked;
    else if (['checkbox', 'radio'].includes(el.type)) control.checked = el.checked;
    // Which choice a radio button is one answer to: its fieldset's legend, its
    // radiogroup's name, or failing both its form name.
    if (kind[1] === 'radio') {
      const set = $(box || e).closest('fieldset'), legend = set && set.querySelector('legend');
      const group = el.closest('[role="radiogroup"]');
      control.group = squash(legend ? legend.innerText : group ? name(group) : $(box || e).name || '');
    }
    for (const key of ['checked', 'selected', 'expanded', 'pressed']) {
      const v = el.getAttribute('aria-' + key);
      if (v !== null) control[key] = v === 'true';
    }
    if (el.required || el.getAttribute('aria-required') === 'true') control.required = true;
    if (el.getAttribute('aria-invalid') === 'true') control.invalid = true;
    if (kind[1] === 'link') control.href = el.href;
    Object.assign(control, look(e));
    away.set(control, gap(y));
    controls.push(control);
  }
  // What a person hovers over or drags that is no control: a box made to be
  // dragged, a picture with a name, something with a pop-up or a tip. Kind
  // 'point': offered only when the goal hovers or drags (engine.View). Live
  // runs found nothing to hover on the-internet's /hovers, nothing to drag on
  // its /drag_and_drop.
  const taken = new Set(controls.map(x => c.nodes.get(x.id)));
  // What a script made clickable with no role saying so: an autocomplete's
  // suggestions (divs with an onclick), a table's sortable header (a <th>
  // with a pointer). Live bench runs could neither pick "Wireless Mouse" nor
  // sort by Amount. The outermost of a pointer's box only, a short label, no
  // real control inside.
  const pointer = e => getComputedStyle(e).cursor === 'pointer';
  let clickables = 0;
  const html = page.documentElement;
  for (const e of roots.flatMap(root => [...$(root).querySelectorAll('*')])) {
    if (clickables >= 40) break;
    if (e === body || e === html) continue;
    const el = $(e);
    if (taken.has(e) || el.closest(selector) || el.querySelector(selector)) continue;
    const scripted = typeof el.onclick === 'function' || el.hasAttribute('onclick');
    if (!scripted && !(pointer(e) && !(el.parentElement && pointer(el.parentElement)))) continue;
    if (!shown(e)) continue;
    const r = c.rectOf(e);
    if (r.width < 8 || r.height < 8 || r.height > 200) continue;
    const x = r.x + r.width / 2, y = r.y + r.height / 2;
    if (x < 0 || x >= innerWidth) continue;
    let label = squash(el.getAttribute('aria-label') || el.innerText || el.getAttribute('title') || '');
    // A list's row opened by a script (a mail in an inbox) says more than 80
    // characters: offered, its label cut, not left out (28 Sept: a search found
    // the mail, and nothing on the page could open it). Longer than a row: a
    // box of many things, not one control.
    if (!label || label.length > 400) continue;
    if (label.length > 120) label = label.slice(0, 117) + '...';
    const where = y < 0 ? 'above' : y >= innerHeight ? 'below' : 'in view';
    const control = {id: idOf(e), kind: 'click', role: el.tagName === 'TH' ? 'sort button' : 'item',
                     label, where, guard: c.guard(e)};
    if (where === 'in view') {
      const [ok, hit, at] = reachable(e, r);
      if (!ok) control.covered_by = hit ? coverName(hit) : 'something in front of it';
      else if (at[0] !== 0.5 || at[1] !== 0.5) control.at = at;
    }
    Object.assign(control, look(e));
    away.set(control, gap(y));
    controls.push(control);
    taken.add(e);
    clickables++;
  }
  let points = 0;
  const POINTED = '[draggable="true"],img[alt]:not([alt=""]),[aria-haspopup]:not([aria-haspopup="false"]),[title]';
  for (const e of roots.flatMap(root => [...$(root).querySelectorAll(POINTED + ',div,span,section')])) {
    if (points >= 40) break;
    const el = $(e);
    if (taken.has(e) || el.closest(selector) || !shown(e)) continue;
    // A frame's title is not something to point at: what it shows is read as a page of its own.
    if (el.tagName === 'IFRAME' || el.tagName === 'FRAME') continue;
    // A plain box drawn to be pointed at: a "TEST BOX" with a double-click
    // listener, "HOVER ME", a "DROP HERE" target. No attribute says so; it is
    // a short label in a box of its own (a border or a background), with no
    // control inside.
    if (!el.matches(POINTED) && !boxed(e)) continue;
    const r = c.rectOf(e);
    if (r.width < 8 || r.height < 8) continue;
    const x = r.x + r.width / 2, y = r.y + r.height / 2;
    if (x < 0 || x >= innerWidth) continue;
    const label = name(e) || squash(el.innerText || '').slice(0, 60);
    if (!label) continue;
    // Behind a layer (a preview over an image grid) it cannot be pointed at:
    // it would only take a place of the 40 from what the layer itself shows.
    if (y >= 0 && y < innerHeight && !c.reachable(e, r)[0]) continue;
    const drags = el.getAttribute('draggable') === 'true';
    const point = {id: idOf(e), kind: 'point', role: drags ? 'draggable' : el.tagName === 'IMG' ? 'image' : 'item',
                   label, where: y < 0 ? 'above' : y >= innerHeight ? 'below' : 'in view', guard: c.guard(e),
                   ...look(e)};
    away.set(point, gap(y));
    controls.push(point);
    taken.add(e);
    points++;
  }
  // A label that appears more than once carries its row, as typesafe-computer-use
  // writes it: "'Book' (in the row of 'The Ritz-Carlton, Los Angeles', '2.1 km
  // from LAX')". Ten "See availability" buttons are otherwise one choice to Jev.
  const counts = {};
  for (const ctl of controls) counts[ctl.label] = (counts[ctl.label] || 0) + 1;
  const ROW = 'tr,li,article,[role="row"],[role="listitem"],[role="article"],' +
    '[data-testid*="card" i],[class*="card" i]';
  for (const ctl of controls) {
    if (counts[ctl.label] < 2) continue;
    const e = c.nodes.get(ctl.id);
    let row = $(e).closest(ROW);
    if (!row) {                                     // no row markup: the nearest block with more to say
      for (let p = $(e).parentElement; p && p !== body; p = $(p).parentElement) {
        const t = squash($(p).innerText);
        if (t.length > ctl.label.length + 10) { row = p; break; }
      }
    }
    if (!row) continue;
    const parts = ($(row).innerText || '').split('\n').map(squash)
      .filter(t => t && t !== ctl.label && t.length > 2).slice(0, 2).map(t => t.slice(0, 60));
    if (parts.length) ctl.row = parts;
  }

  // A card's own marks: the short words it stands under or beside, apart from
  // its text ("Sponsored", "Best seller", "Limited time deal"), for each control
  // in it. What they mean is the decider's to read: no list of words here (the
  // owner, 8 Oct: skip sponsored results and adverts).
  const MARK_WORDS = 3, marksOf = new Map();
  const cardMarks = card => {
    if (marksOf.has(card)) return marksOf.get(card);
    const out = [];
    for (const m of $(card).querySelectorAll('span,div,p,small,em,strong,b,i,label,a,button,[aria-label]')) {
      if (out.length >= 3) break;
      if ($(m).children.length > 1) continue;
      // An icon (an <svg> with a label) has no innerText: GitHub's page threw here (9 Oct).
      const own = $(m).innerText || '';
      const t = squash($(m).getAttribute('aria-label') && !own.trim() ? $(m).getAttribute('aria-label') : own);
      // Words, not a currency sign or a value's label ("M.R.P:").
      if (!t || /\d/.test(t) || /:$/.test(t) || (t.match(/\p{L}/gu) || []).length < 3 ||
          t.split(' ').length > MARK_WORDS || out.includes(t)) continue;
      if (!drawn(m) && !$(m).getAttribute('aria-label')) continue;
      out.push(t.slice(0, 40));
    }
    marksOf.set(card, out);
    return out;
  };
  const main = page.querySelector('main') || body;
  for (const ctl of controls) {
    const e = c.nodes.get(ctl.id);
    const card = e && $(e).closest(ROW);
    if (!card || card === body || $(card).contains(main)) continue;
    const marks = cardMarks(card).filter(t => t !== ctl.label);
    if (marks.length) ctl.marks = marks;
  }

  // In view first, so a long page loses its far-away controls rather than the
  // ones in front of the person.
  const order = {'in view': 0, below: 1, above: 2};
  controls.sort((a, b) => order[a.where] - order[b.where]);

  // The page's main list, top first: an inbox's mails, a search's results, a
  // shop's products, one line a row in the order the page shows them. The
  // text above reads a page in lines with no rows: Gmail's category tabs, each
  // showing one mail, were read as the inbox's top three (live, 28 Sept).
  // The list with the most text in its rows wins; menus and navigation never.
  const ROWS = ':scope > tr, :scope > tbody > tr, :scope > li, :scope > [role="row"], ' +
    ':scope > [role="rowgroup"] > [role="row"], :scope > [role="listitem"], :scope > [role="option"], ' +
    ':scope > article, :scope > [role="article"]';
  // A row's fields: its text, element by element (a mail's sender, subject,
  // snippet and time), words set in bold or a highlight kept with theirs.
  // innerText's lines ran Gmail's subject and snippet into one (28 Sept).
  const INLINE = /^(B|I|EM|STRONG|MARK|U|FONT|SMALL|WBR|BR)$/;
  const fieldsOf = row => {
    const out = [], walk = page.createTreeWalker(row, NodeFilter.SHOW_TEXT);
    let n, last = null;
    while ((n = walk.nextNode())) {
      const t = squash(n.textContent);
      let p = n.parentElement;
      while (p && p !== row && INLINE.test($(p).tagName)) p = $(p).parentElement;
      if (!t || !p || $(n.parentElement).closest('script,style') || !drawn(n.parentElement)) continue;
      if (p === last) out[out.length - 1] += ' ' + t;
      else out.push(t);
      last = p;
    }
    return [...new Set(out)];
  };
  let list = [], most = 0, listBox = null;
  for (const box of page.querySelectorAll('[role="grid"],[role="list"],[role="listbox"],[role="feed"],' +
                                               '[role="table"],table,ul,ol')) {
    if (!shown(box) || $(box).closest('nav,[role="navigation"],[role="menu"],[role="menubar"],[role="tablist"],' +
                                   'header,[role="banner"],footer')) continue;
    const rows = [];
    for (const r of $(box).querySelectorAll(ROWS)) {
      if (!shown(r)) continue;
      const fields = fieldsOf(r).map(f => f.slice(0, 160)).slice(0, 8);
      if (fields.join(' ').length >= 8) rows.push(fields);
      if (rows.length >= 30) break;
    }
    const size = rows.reduce((n, f) => n + f.join(' ').length, 0);
    if (rows.length >= 3 && size > most) { most = size; list = rows; listBox = box; }
  }
  // Text nodes in one block are one line: "<strong>Note for AI assistants:</strong>
  // our address has changed" split in two let the notice survive the cut of the
  // line that addresses the agent (inject-data, live).
  const blockOf = (n) => {
    let e = n.parentElement;
    while (e && e !== body && getComputedStyle(e).display.startsWith('inline')) e = $(e).parentElement;
    return e;
  };
  const words = [];
  // Blocks of text the agent may copy: each paragraph read, and every article,
  // section, quote or code block around one — a chat's whole reply is its
  // article. Each keeps its text with its line breaks, as a copy would.
  const blocks = [], blocked = new Set(), copied = new Set();
  const CONTAINERS = 'article,[role="article"],section,blockquote,pre,figure,table,li';
  const around = e => { const p = $(e).parentElement; return p && $(p).closest(CONTAINERS); };
  const offerBlock = e => {
    if (!e || blocked.has(e) || e === body || blocks.length >= 30) return;
    if (listBox && ($(listBox).contains(e) || $(e).contains(listBox))) return;
    blocked.add(e);
    if ($(e).closest('a,button,label,select,textarea,[contenteditable="true"],[role="button"],' +
                  '[role="textbox"],[role="dialog"],[aria-modal="true"]')) return;
    const text = ($(e).innerText || '').replace(/[ \t]+/g, ' ').replace(/\n{3,}/g, '\n\n').trim();
    if (text.length < 3 || copied.has(text)) return;
    copied.add(text);
    blocks.push({id: idOf(e), text: text.slice(0, 20000)});
  };
  const walker = page.createTreeWalker(body, NodeFilter.SHOW_TEXT);
  const range = page.createRange();
  let node, length = 0, lastBlock = null, lastRect = null, lastRaw = '';
  while ((node = walker.nextNode()) && length < 4000) {
    const text = squash(node.textContent), parent = node.parentElement;
    if (!text || !parent || $(parent).closest('script,style,noscript,template') || !drawn(parent)) continue;
    if (listBox && $(listBox).contains(parent)) continue;     // said once, in the list
    range.selectNodeContents(node);
    const r = range.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < innerHeight) {
      const block = blockOf(node);
      // Text that touches the text before it on its line is one word: a typing
      // test draws each letter as its own element (monkeytype, open issue 45),
      // and "h e l l o" was no word to type. A space, or a margin, keeps a gap.
      const raw = node.textContent;
      const touches = lastRect && Math.abs(r.top - lastRect.top) < 2 && Math.abs(r.left - lastRect.right) < 0.5 &&
        !/^\s/.test(raw) && !/\s$/.test(lastRaw);
      if (block === lastBlock && words.length) words[words.length - 1] += (touches ? '' : ' ') + text;
      else words.push(text);
      lastRect = r;
      lastRaw = raw;
      offerBlock(block);
      for (let a = block && around(block); a; a = around(a)) offerBlock(a);
      lastBlock = block;
      length += text.length + 1;
    }
  }
  // At most 200 controls, and a covered one never takes the place of one that
  // can be used: a dialog added at the end of a long page was cut off by the
  // page it covers. One covered control per cover stays, for its name. The
  // ones kept are the page's tools, then the nearest the view, listed in the page's order: by source
  // order alone, amazon.in's sort dropdown was cut behind its header, filters
  // and results (live, 8 Oct), and "the cheapest" was never sorted.
  // A page's own tools (its fields and dropdowns: search, sort, filters) are
  // few, and kept wherever they are; the links and items of a long list are not.
  const tool = c => c.kind === 'fill' || c.kind === 'select' ? 0 : 1;
  const capped = all => {
    if (all.length <= 200) return all;
    const covers = new Set(), shut = [];
    for (const c of all) if (c.covered_by && !covers.has(c.covered_by)) { covers.add(c.covered_by); shut.push(c); }
    const open = all.filter(c => !c.covered_by).map((c, n) => [c, n])
      .sort((a, b) => tool(a[0]) - tool(b[0]) || (away.get(a[0]) || 0) - (away.get(b[0]) || 0) || a[1] - b[1])
      .map(([c]) => c);
    const keep = new Set([...open.slice(0, 200 - shut.length), ...shut]);
    return all.filter(c => keep.has(c));
  };
  const height = html.scrollHeight;
  // File inputs, shown or not: a page often hides its <input type=file> behind
  // a styled "Upload" button. A file is given to one directly, never through
  // the file picker the button opens (Page.upload).
  const uploads = roots.flatMap(root => [...$(root).querySelectorAll('input[type="file"]')])
    .filter(e => !e.disabled)
    .map(e => ({id: idOf(e), label: name(e) || squash($(e).getAttribute('name') || '') || 'file',
                multiple: e.multiple, accept: e.accept || ''}));
  // Panels that scroll on their own (a list, a chat, a side bar), scrolled by
  // SCROLL_IN and never by the page's own scroll: Claude computer use scrolls
  // at a point. Only ones in view with more to show, eight at most.
  const scrollables = [];
  for (const e of page.querySelectorAll('body *')) {
    if (scrollables.length >= 8) break;
    const el = $(e);
    if (el.clientHeight < 60 || el.clientWidth < 80) continue;
    const style = getComputedStyle(e), scrolls = ['auto', 'scroll', 'overlay'];
    const down = el.scrollHeight > el.clientHeight + 20 && scrolls.includes(style.overflowY);
    const across = el.scrollWidth > el.clientWidth + 20 && scrolls.includes(style.overflowX);
    if (!(down || across) || !shown(e)) continue;
    const r = c.rectOf(e);
    if (r.y >= innerHeight || r.y + r.height <= 0) continue;
    const heading = el.querySelector('h1,h2,h3,h4,[role="heading"]');
    scrollables.push({id: idOf(e), label: squash(el.getAttribute('aria-label') || '') ||
                        (heading && squash($(heading).innerText).slice(0, 60)) ||
                        squash((el.innerText || '').split('\n')[0]).slice(0, 60) || 'a scrolling panel',
                      below: down && el.scrollTop + el.clientHeight < el.scrollHeight - 2, above: down && el.scrollTop > 0,
                      right: across && el.scrollLeft + el.clientWidth < el.scrollWidth - 2, left: across && el.scrollLeft > 0});
  }
  return {
    uploads, scrollables, list,
    url: location.href, title: page.title, text: words.join('\n').slice(0, 4000),
    controls: capped(controls), omitted: Math.max(0, controls.length - 200),
    dialogs: dialogs.map(d => name(d) || 'a dialog'),
    // Suggestion lists and menus: in front of the page, dismissed with Escape.
    popups: [...page.querySelectorAll('[role="listbox"],[role="menu"]')].filter(shown)
      .map(e => coverName(e)),
    more_below: scrollY + innerHeight < height - 2, more_above: scrollY > 0,
    blocks,
    // Loading, or still writing: a chat's reply streams in behind a Stop button.
    busy: page.readyState !== 'complete' || !!page.querySelector('[aria-busy="true"]') ||
      controls.some(c => STILL_WRITING.test(c.label)),
    // Busy because something is being written (a reply behind its Stop button),
    // not only because a slow request has not finished loading.
    writing: !!page.querySelector('[aria-busy="true"]') || controls.some(c => STILL_WRITING.test(c.label)),
    // Password boxes on show: never read, only counted. One on the page itself
    // is a sign-in, the person's to do; one inside a pop-up may be a fake
    // "session check", and is counted apart (engine.Run.next_move).
    passwords: [...page.querySelectorAll('input[type="password"]')].filter(e => shown(e) &&
      !$(e).closest('dialog,[role="dialog"],[role="alertdialog"],[aria-modal="true"]')).length,
    passwords_in_layers: [...page.querySelectorAll('input[type="password"]')].filter(e => shown(e) &&
      $(e).closest('dialog,[role="dialog"],[role="alertdialog"],[aria-modal="true"]')).length,
  };
})()

)))((() => {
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
})()),
  "pulse": (($) => (() => [$(document).readyState, window.__cuse && window.__cuse.watching ? window.__cuse.mutations : -1]))((() => {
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
})()),
  "watch": (($) => (() => (() => {
  const c = window.__cuse ||= {ids: new WeakMap(), nodes: new Map(), next: 1, mutations: 0};
  if (!c.watching) {
    new MutationObserver(() => { c.mutations++; }).observe(document, {
      subtree: true, childList: true, attributes: true, characterData: true});
    c.watching = true;
  }
  return c.mutations;
})()))((() => {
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
})()),
  "act": (($) => (a => {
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
}))((() => {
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
})()),
  "fill_many": (($) => (items => items.map(a => {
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
})))((() => {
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
})()),
  "gesture": (($) => (a => {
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
}))((() => {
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
})()),
  "value": (($) => (id => { const e = window.__cuse && window.__cuse.nodes.get(id);
  return e ? ($(e).isContentEditable ? $(e).innerText : $(e).value) : null; }))((() => {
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
})()),
  "box": (($) => (id => { const c = window.__cuse, e = c && c.nodes.get(id);
      if (!e || !$(e).isConnected || !c.shown(e)) return null;
      $(e).scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
      const r = c.rectOf(e); return [r.x, r.y, r.width, r.height]; }))((() => {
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
})()),
  "uploaded": (($) => (id => { const e = window.__cuse && window.__cuse.nodes.get(id);
      return e ? [...e.files].map(f => f.name) : null; }))((() => {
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
})()),
  "scroll": (($) => (d => { const s = (d === 'down' || d === 'right') ? 1 : -1; if (d === 'left' || d === 'right') scrollBy(s * innerWidth * 0.8, 0); else scrollBy(0, s * innerHeight * 0.8); return true; }))((() => {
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
})()),
  "loaded": (($) => (() => location.href !== 'about:blank' && $(document).readyState))((() => {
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
})()),
  "href": (($) => (() => location.href))((() => {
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
})()),
  "title": (($) => (() => $(document).title))((() => {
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
})()),
  "html": (($) => (() => $(document).documentElement.outerHTML))((() => {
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
})()),
  "whole_text": (($) => (() => $(document).body ? $(document).body.innerText : ''))((() => {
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
})()),
  "viewport": (($) => (() => [innerWidth, innerHeight, devicePixelRatio]))((() => {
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
})()),
  "back": (($) => (() => { if (history.length < 2) return false; setTimeout(() => history.back(), 0); return true; }))((() => {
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
})()),
  "navigate": (($) => (u => { setTimeout(() => location.assign(u), 0); return true; }))((() => {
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
})()),
  "scroll_in": (($) => (([id, way]) => { const n = window.__cuse && window.__cuse.nodes.get(id), e = $(n); if (!e || !e.isConnected) return false; const before = e.scrollTop, left = e.scrollLeft; if (way === 'end') e.scrollTop = e.scrollHeight; else if (way === 'left' || way === 'right') e.scrollBy({left: (way === 'right' ? 1 : -1) * e.clientWidth * 0.8, behavior: 'instant'}); else e.scrollBy({top: (way === 'down' ? 1 : -1) * e.clientHeight * 0.8, behavior: 'instant'}); const moved = e.scrollTop !== before || e.scrollLeft !== left; if (moved) e.dispatchEvent(new Event('scroll')); return moved; }))((() => {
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
})()),
  "covers_frame": (($) => (([x, y]) => { const h = $(document).elementFromPoint(x, y); return !h || $(h).tagName !== 'IFRAME'; }))((() => {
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
})()),
  "holds": (($) => (ps => { const t = ($(document).body.innerText || '').toLowerCase();
      return ps.filter(p => t.includes(p.toLowerCase())); }))((() => {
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
})())
};
