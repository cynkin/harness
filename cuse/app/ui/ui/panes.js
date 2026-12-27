// Panes (docs/designs/app.md, "Panes"; docs/designs/app-v4.md, section 6 "Arranging"): a main
// pane that is always shown (the conversation) and three docks: left of it, right of it, below it.
// A dock is a row of columns; a column is a stack of groups; a group holds tabs (the modules).
// A module drags by its 32 px header: onto an edge of the conversation (dock left, right or
// below), into another group as a tab, or onto an edge of a group (split). Drop targets show as
// outlines while dragging. The guardrails: the conversation is never narrower than MIN_MAIN and a
// module never narrower than MIN_MODULE; a drop that would break that is refused and shown greyed.
// Splitters resize on an 8 px grid. The layout is handed to `persist` (ui/layout_store.js keeps it
// as the server's ui.layout); `adopt` takes a layout read later without saving it again.
//
// layout = { left|right|bottom: { size, cols: [{ grow, groups: [{ tabs: [id…], active, grow }] }] } }
import { h, clear } from '../dom.js';
import { icon } from '../icons.js';
import { zoomOf } from './pop.js';
import { fold } from './motion.js';

const DRAG_START = 5;            // pixels before a press on a header becomes a drag
export const MIN_MAIN = 560, MIN_MODULE = 280, MIN_GROUP = 120, GRID = 8;
const MIN_BOTTOM = 160, HEAD = 32;
const snap = (px) => Math.round(px / GRID) * GRID;
const SIDE_WORD = { left: 'Left dock', right: 'Right dock', bottom: 'Bottom dock' };

export function createPanes({ main, panes, render, defaults, aliases = {}, initial = null, persist = () => {}, onLayout, onClose, onReveal }) {
  const known = new Map(panes.map((p) => [p.id, p]));
  const bodies = new Map();
  const SIDES = ['left', 'right', 'bottom'];
  const DEF_SIZE = { left: 340, right: 340, bottom: 256 };
  let layout = clean(initial) || clean(clone(defaults));
  const root = h('div', { class: 'pn-root' });
  const mainWrap = h('div', { class: 'pn-mainwrap' });
  const mainSlot = h('div', { class: 'pn-main' }, main);
  const lastAt = new Map();       // id -> where a hidden module was, so showing it puts it back
  let drag = null;

  function clone(x) { return JSON.parse(JSON.stringify(x)); }
  /** A layout from storage or the defaults, in the columns form; older forms and pane names are converted. */
  function clean(l) {
    if (!l || typeof l !== 'object') return null;
    const seen = new Set();
    const name = (t) => aliases[t] || t;
    const group = (g) => {
      const tabs = (g?.tabs || []).map(name).filter((t) => known.has(t) && !seen.has(t) && seen.add(t));
      return { tabs, active: tabs.includes(name(g?.active)) ? name(g.active) : tabs[0], grow: +g?.grow > 0 ? +g.grow : 1, ...(g?.fold === true ? { fold: true } : {}), ...(g?.tuck === true ? { tuck: true } : {}) };
    };
    const out = {};
    for (const side of SIDES) {
      const d = l[side] && typeof l[side] === 'object' ? l[side] : {};
      let cols;
      if (Array.isArray(d.cols)) cols = d.cols.map((c) => ({ grow: +c?.grow > 0 ? +c.grow : 1, groups: (c?.groups || []).map(group) }));
      else {
        // The older form: groups and one direction for the whole dock.
        const gs = (Array.isArray(d.groups) ? d.groups : []).map(group);
        const row = d.dir ? d.dir === 'row' : side === 'bottom';
        cols = row ? gs.map((g) => ({ grow: g.grow, groups: [{ ...g, grow: 1 }] })) : [{ grow: 1, groups: gs }];
      }
      for (const c of cols) c.groups = c.groups.filter((g) => g.tabs.length);
      out[side] = { size: +d.size > 0 ? +d.size : DEF_SIZE[side], cols: cols.filter((c) => c.groups.length), ...(+d.base > 0 ? { base: +d.base } : {}) };
    }
    return out;
  }
  function keep() { persist(clone(layout)); onLayout?.(); }
  function bodyOf(id) {
    if (!bodies.has(id)) bodies.set(id, h('div', { class: 'pn-pane', role: 'tabpanel', id: `pn-${id}`, tabindex: '-1', 'aria-label': known.get(id)?.title || id }));
    return bodies.get(id);
  }
  function where(id, l = layout) {
    for (const side of SIDES) {
      const cols = l[side].cols;
      for (let ci = 0; ci < cols.length; ci++) {
        const gi = cols[ci].groups.findIndex((g) => g.tabs.includes(id));
        if (gi >= 0) return { side, ci, gi, c: cols[ci], g: cols[ci].groups[gi] };
      }
    }
    return null;
  }
  const allGroups = (side) => layout[side].cols.flatMap((c) => c.groups);
  const isOpen = (id) => !!where(id);
  const shownIds = () => SIDES.flatMap((s) => allGroups(s).map((g) => g.active));
  const hasDock = (side, l = layout) => l[side].cols.length > 0;

  // --- room: the conversation keeps MIN_MAIN, each module MIN_MODULE ---

  const rootWidth = () => root.getBoundingClientRect().width / zoomOf();
  const need = (l, s) => MIN_MODULE * l[s].cols.length;                  // the least a dock can be
  const want = (l, s) => (l[s].cols.length ? Math.max(l[s].size, need(l, s)) : 0);
  const gaps = (l) => (hasDock('left', l) ? 1 : 0) + (hasDock('right', l) ? 1 : 0);
  /** The width the conversation has left at the least, for layout l (Infinity before the page is laid out). */
  function roomFor(l) {
    const W = rootWidth();
    if (!W) return Infinity;
    const conv = W - need(l, 'left') - need(l, 'right') - gaps(l);
    // Modules below sit side by side under the conversation; each needs MIN_MODULE too.
    return Math.min(conv, l.bottom.cols.length ? conv - need(l, 'bottom') + MIN_MAIN : conv);
  }
  /** Side docks at the width they want, narrowed (never below their modules' least) until the
   * conversation has MIN_MAIN. A window too narrow for a dock even at its least folds it away
   * (the left one first) until there is room again; the saved layout is not changed. */
  let folded = { left: false, right: false };
  function fit() {
    const W = rootWidth();
    if (!W) return;
    const fold = { left: false, right: false };
    const room = () => W - MIN_MAIN - ['left', 'right'].reduce((a, s) => a + (hasDock(s) && !fold[s] ? need(layout, s) + 1 : 0), 0);
    for (const s of ['left', 'right']) if (hasDock(s) && room() < 0) fold[s] = true;
    for (const s of ['left', 'right']) for (const n of root.querySelectorAll(`:scope > .pn-${s}, :scope > .pn-split-${s}`)) n.classList.toggle('pn-folded', fold[s]);
    const changed = fold.left !== folded.left || fold.right !== folded.right;
    folded = fold;
    if (changed) queueMicrotask(() => onLayout?.());
    const eff = { left: fold.left ? 0 : want(layout, 'left'), right: fold.right ? 0 : want(layout, 'right') };
    let over = eff.left + eff.right + (hasDock('left') && !fold.left ? 1 : 0) + (hasDock('right') && !fold.right ? 1 : 0) + MIN_MAIN - W;
    while (over > 0) {
      const spare = (s) => eff[s] - need(layout, s);
      const s = spare('left') >= spare('right') ? 'left' : 'right';
      const d = Math.min(spare(s), over);
      if (d <= 0) break;
      eff[s] -= d; over -= d;
    }
    root.style.setProperty('--pn-left', `${eff.left}px`);
    root.style.setProperty('--pn-right', `${eff.right}px`);
    root.style.setProperty('--pn-bottom', `${layout.bottom.size}px`);
    return eff;
  }
  new ResizeObserver(() => fit()).observe(root);

  // --- building ---

  const calm = () => document.documentElement.classList.contains('reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;
  let before = { left: hasDock('left'), right: hasDock('right'), bottom: hasDock('bottom'), shown: new Set() };
  function build() {
    // The main pane is never taken out of the page: that would reset the chat's scroll.
    if (mainSlot.parentNode !== mainWrap) mainWrap.prepend(mainSlot);
    for (const n of [...mainWrap.children]) if (n !== mainSlot) n.remove();
    const b = hasDock('bottom') ? dock('bottom') : null;
    if (b) mainWrap.append(splitter('bottom'), b);
    if (mainWrap.parentNode !== root) root.append(mainWrap);
    for (const n of [...root.children]) if (n !== mainWrap) n.remove();
    const l = hasDock('left') ? dock('left') : null;
    if (l) root.prepend(l, splitter('left'));
    const r = hasDock('right') ? dock('right') : null;
    if (r) root.append(splitter('right'), r);
    if (!calm()) {
      if (r && !before.right) r.classList.add('pn-enter');
      if (b && !before.bottom) b.classList.add('pn-enter');
      if (l && !before.left) slideIn(l);
      for (const id of shownIds()) if (!before.shown.has(id)) bodyOf(id).closest('.pn-body')?.classList.add('pn-fade');
    }
    before = { left: !!l, right: !!r, bottom: !!b, shown: new Set(shownIds()) };
    fit();
    for (const id of shownIds()) paint(id);
  }
  // The left dock arrives from the left on the smooth spring (a transition, so it can be interrupted).
  function slideIn(node) {
    const cs = getComputedStyle(document.documentElement);
    node.animate([{ opacity: 0, transform: 'translateX(-16px)' }, { opacity: 1, transform: 'none' }],
      { duration: parseFloat(cs.getPropertyValue('--dur-smooth')) || 0, easing: cs.getPropertyValue('--spring-smooth').trim() || 'ease-out' });
  }
  /** A module's body, or its one-sentence empty state when it says it has nothing to show. */
  function paint(id) {
    const p = known.get(id), body = bodyOf(id);
    heads(id);
    // A module as tall as what it holds is one line while it holds nothing ("Changes  none yet").
    const grp = body.closest('.pn-group'), none = !!(p?.none && p.isEmpty?.());
    grp?.classList.toggle('pn-none', none);
    grp?.querySelector('.pn-mtab.on')?.toggleAttribute('data-none', none);
    if (none) { clear(body); return; }
    if (p?.empty && p.isEmpty?.()) { if (!body.firstChild?.classList?.contains('pn-empty')) clear(body, h('p', { class: 'pn-empty' }, p.empty)); return; }
    if (body.firstChild?.classList?.contains('pn-empty')) clear(body);
    render(id, body);
  }

  function dock(side) {
    const d = layout[side];
    const el = h('div', { class: `pn-dock pn-${side}${d.cols.length > 1 ? ' pn-row' : ''}` });
    d.cols.forEach((c, ci) => {
      if (ci) el.append(lineSplitter(side, 'col', ci));
      const col = h('div', { class: 'pn-col', style: `flex-grow:${c.grow}` });
      c.groups.forEach((g, gi) => {
        if (gi) col.append(lineSplitter(side, 'group', ci, gi));
        col.append(group(side, ci, gi, g));
      });
      el.append(col);
    });
    return el;
  }

  // A group: a 32 px header with its modules' names (the tabs; each one is also its drag handle),
  // then the active module's body.
  function group(side, ci, gi, g) {
    // A lone module that says so (`fit`) is as tall as what it holds and folds by its header.
    const fits = g.tabs.length === 1 && !!known.get(g.active)?.fit;
    const tabs = g.tabs.map((id) => {
      const p = known.get(id), on = id === g.active, n = p.badge?.() || '';
      const t = h('button', { class: `pn-mtab${on ? ' on' : ''}`, type: 'button', role: 'tab', 'aria-selected': String(on), 'aria-controls': `pn-${id}`, tabindex: on ? '0' : '-1',
        title: `${p.title}: drag to move${fits ? ', click to fold' : ''}`, 'aria-expanded': fits ? String(!g.fold) : null, dataset: { id }, onclick: () => { if (drag?.moved) return; if (fits) foldGroup(g, box); else activate(id, true); } },
        fits ? icon('chevronRight', 'pn-chev') : null,
      h('span', { class: 'pn-mtab-name' }, p.title), h('span', { class: 'pn-n', hidden: !n }, n));
      t.addEventListener('pointerdown', (ev) => pressTab(ev, id, t));
      t.addEventListener('keydown', (ev) => {
        const d = { ArrowLeft: -1, ArrowRight: 1 }[ev.key];
        if (!d || g.tabs.length < 2) return;
        ev.preventDefault();
        const next = g.tabs[(g.tabs.indexOf(id) + d + g.tabs.length) % g.tabs.length];
        activate(next, true);
      });
      return t;
    });
    const p = known.get(g.active);
    const none = h('span', { class: 'pn-word' }, p.none || '');
    const head = h('div', { class: 'pn-head', dataset: { id: g.active } },
      h('div', { class: 'pn-mtabs', role: 'tablist', 'aria-label': g.tabs.length > 1 ? 'Modules here' : p.title }, tabs),
      none,
      h('div', { class: 'pn-tools' }, p.tools?.() || null),
      h('button', { class: 'pn-x', type: 'button', 'aria-label': `Hide ${p.title}`, title: `Hide ${p.title} (the Layout menu shows it again)`, onclick: () => close(g.active) }, icon('x')));
    // The empty part of the header drags the module that shows.
    head.addEventListener('pointerdown', (ev) => { if (!ev.target.closest('.pn-mtab, .pn-x, .pn-tools > *')) pressTab(ev, g.active, head); });
    // A double-click on the header is the module's own (Screen: onto the stage, app-v4.md 6a).
    head.addEventListener('dblclick', (ev) => { if (!ev.target.closest('.pn-x, .pn-tools > *')) known.get(g.active)?.onDouble?.(); });
    const body = h('div', { class: 'pn-body' }, bodyOf(g.active));
    body.hidden = fits && !!g.fold;
    const box = h('section', { class: `pn-group${fits ? ' pn-fit' : ''}`, dataset: { side, ci: String(ci), gi: String(gi) }, style: `flex-grow:${g.grow}` }, head, body);
    return box;
  }
  function foldGroup(g, box) {
    if (box.classList.contains('pn-none')) return;
    if (g.fold) delete g.fold; else g.fold = true;
    delete g.tuck;
    box.querySelector('.pn-mtab').setAttribute('aria-expanded', String(!g.fold));
    fold(box.querySelector('.pn-body'), !g.fold);
    keep();
  }

  /** A module's count beside its name and, when it is the one showing, its header tools (Undo all, the Log's filter), redrawn in place. */
  function heads(id) {
    const p = known.get(id);
    if (!p) return;
    const n = p.badge?.() || '';
    for (const c of root.querySelectorAll(`.pn-mtab[data-id="${CSS.escape(id)}"] > .pn-n`)) { c.textContent = n; c.hidden = !n; }
    const slot = root.querySelector(`.pn-head[data-id="${CSS.escape(id)}"] > .pn-tools`);
    if (!slot) return;
    const t = p.tools?.() || null;
    if (t ? slot.firstChild !== t || slot.childNodes.length !== 1 : slot.firstChild) clear(slot, t);
  }

  // --- changes (each finds its target again after the tab leaves, so indexes never go stale) ---

  function activate(id, focus = false) {
    const w = where(id);
    if (!w) return;
    if (w.g.active !== id) { w.g.active = id; keep(); build(); }
    if (focus) requestAnimationFrame(() => root.querySelector(`.pn-mtab[data-id="${CSS.escape(id)}"]`)?.focus({ preventScroll: true }));
  }
  function take(id) {
    const w = where(id);
    if (!w) return;
    w.g.tabs.splice(w.g.tabs.indexOf(id), 1);
    if (w.g.active === id) w.g.active = w.g.tabs[0];
    if (!w.g.tabs.length) w.c.groups.splice(w.gi, 1);
    if (!w.c.groups.length) layout[w.side].cols.splice(w.ci, 1);
  }
  const ref = (side, ci, gi) => { const c = layout[side].cols[ci]; return { c, g: c?.groups[gi] }; };
  /** A dock that gains a column is widened so each column keeps MIN_MODULE. */
  function widen(side) {
    if (side === 'bottom') return;
    const d = layout[side];
    if (d.cols.length > 1) d.size = Math.max(d.size, MIN_MODULE * d.cols.length);
  }
  /** id joins group ci/gi of side as a tab, and shows. */
  function tabInto(id, side, ci, gi) {
    const t = ref(side, ci, gi);
    if (!t.g || t.g.tabs.includes(id)) return;
    take(id);
    t.g.tabs.push(id); t.g.active = id;
  }
  /** id as a group of its own under group ci/gi of side (at the end of the dock if gone). */
  function openIn(id, side, ci, gi) {
    const t = ref(side, ci, gi);
    if (t.g && t.g.tabs.includes(id) && t.g.tabs.length === 1) return;
    take(id);
    const cols = layout[side].cols;
    const fresh = { tabs: [id], active: id, grow: 1 };
    if (t.c && cols.includes(t.c)) {
      const at = t.c.groups.indexOf(t.g);
      t.c.groups.splice(at < 0 ? t.c.groups.length : at + 1, 0, fresh);
    } else {
      if (!cols.length) cols.push({ grow: 1, groups: [] });
      cols[cols.length - 1].groups.push(fresh);
    }
  }
  /** A new group for the tab beside (right, left) or over/under (up, down) group ci/gi of side. */
  function splitAt(id, side, ci, gi, dir) {
    const t = ref(side, ci, gi);
    const w = where(id);
    // Dropping a lone tab next to its own group would change nothing.
    if (w && w.g === t.g && w.g.tabs.length === 1) return;
    take(id);
    const cols = layout[side].cols;
    const fresh = { tabs: [id], active: id, grow: 1 };
    let c = cols.indexOf(t.c);
    if (dir === 'left' || dir === 'right') {
      if (c < 0) c = dir === 'left' ? 0 : cols.length;
      else if (dir === 'right') c += 1;
      cols.splice(c, 0, { grow: 1, groups: [fresh] });
      widen(side);
    } else if (c < 0) cols.push({ grow: 1, groups: [fresh] });
    else {
      let g = t.c.groups.indexOf(t.g);
      if (g < 0) g = dir === 'up' ? 0 : t.c.groups.length;
      else if (dir === 'down') g += 1;
      t.c.groups.splice(g, 0, fresh);
    }
  }
  /** A new column at the start or end of a dock (from a drop on an edge of the conversation). */
  function newCol(id, side, atStart) {
    take(id);
    const cols = layout[side].cols;
    cols.splice(atStart ? 0 : cols.length, 0, { grow: 1, groups: [{ tabs: [id], active: id, grow: 1 }] });
    widen(side);
  }
  function place(t, id) {
    if (t.kind === 'tab') return tabInto(id, t.side, t.ci, t.gi);
    if (t.kind === 'split') return splitAt(id, t.side, t.ci, t.gi, t.dir);
    return newCol(id, t.side, t.atStart);
  }
  /** The layout a change would make, without making it. */
  function trial(fn) {
    const saved = layout;
    layout = clone(saved);
    try { fn(); return layout; } finally { layout = saved; }
  }
  /** False when a drop would leave the conversation under MIN_MAIN (and it has that room now). */
  function allowed(t, id) {
    if (!t || t.kind === 'tab') return true;
    const after = roomFor(trial(() => place(t, id)));
    return after >= MIN_MAIN || after >= roomFor(layout);
  }
  function commit(fn) { fn(); keep(); build(); }

  // A module to read in (`wide`: the width it would like, Document) comes beside the conversation.
  // With room it gets a column of its own; else it stands on top of the right dock, which grows as far
  // as the conversation allows, and the modules under it fold to their headers so it has the height.
  // `tuck` and `base` say what to put back when it goes.
  const OWN_COLUMN = 440;
  function openWide(id, width) {
    const d = layout.right, W = rootWidth(), had = hasDock('right');
    const room = W ? Math.floor((W - MIN_MAIN - 1 - (hasDock('left') ? want(layout, 'left') + 1 : 0)) / GRID) * GRID : width;
    const fresh = { tabs: [id], active: id, grow: 1 }, now = want(layout, 'right');
    const ask = Math.max(MIN_MODULE, lastAt.get(id)?.width || width);
    d.base = d.size;
    if (!had) { d.cols.push({ grow: 1, groups: [fresh] }); d.size = ask; return; }
    if (room - now >= OWN_COLUMN) {
      const w = snap(Math.min(ask, room - now)), sum = d.cols.reduce((a, c) => a + c.grow, 0);
      for (const c of d.cols) c.grow = c.grow / sum * now;
      d.cols.unshift({ grow: w, groups: [fresh] });
      d.size = now + w;
      return;
    }
    for (const g of d.cols[0].groups) if (g.tabs.length === 1 && known.get(g.active)?.fit && !g.fold) { g.fold = true; g.tuck = true; }
    d.cols[0].groups.unshift(fresh);
    d.size = Math.max(d.size, ask);           // fit() gives it less while the window is small
  }
  function wideGone() {
    for (const s of SIDES) for (const g of allGroups(s)) if (g.tuck) { delete g.fold; delete g.tuck; }
    if (layout.right.base) { layout.right.size = layout.right.base; delete layout.right.base; }
  }

  function close(id) {
    const w = where(id);
    if (!w) return;
    const seen = bodyOf(id).closest('.pn-group')?.getBoundingClientRect().width / zoomOf() || 0;
    lastAt.set(id, { side: w.side, ci: w.ci, gi: w.gi, alone: w.g.tabs.length === 1, with: w.g.tabs.filter((t) => t !== id), width: snap(seen) });
    const last = w.g.tabs.length === 1;
    const node = last ? root.querySelector(`.pn-group[data-side="${w.side}"][data-ci="${w.ci}"][data-gi="${w.gi}"]`) : null;
    const done = () => { take(id); if (known.get(id)?.wide) wideGone(); keep(); build(); };
    onClose?.(id);
    if (!node || calm()) return done();
    node.classList.add('pn-leave');
    let ended = false;
    const end = () => { if (!ended) { ended = true; done(); } };
    node.addEventListener('animationend', end, { once: true });
    setTimeout(end, 260);
  }
  // Reset forgets the saved layout (null), so the default in the code is what shows from then on.
  function reset() { layout = clean(clone(defaults)); lastAt.clear(); persist(null); onLayout?.(); build(); }

  /** Where a module goes when it is shown: back where it was hidden, else beside its default neighbours, else its home dock. */
  function home(id) {
    const m = lastAt.get(id), wide = known.get(id)?.wide;
    if (wide && (!m || (m.alone && m.side === 'right'))) return () => openWide(id, wide);
    if (m && !m.alone) {
      const sib = m.with.map((t) => where(t)).find(Boolean);
      // A module that comes first (Screen) goes back to the front of its group's tabs.
      if (sib) return () => { tabInto(id, sib.side, sib.ci, sib.gi); const w = where(id); if (known.get(id)?.first && w) { w.g.tabs.splice(w.g.tabs.indexOf(id), 1); w.g.tabs.unshift(id); } };
    }
    if (m && m.alone && layout[m.side].cols[m.ci]) {
      return () => { layout[m.side].cols[m.ci].groups.splice(Math.min(m.gi, layout[m.side].cols[m.ci].groups.length), 0, { tabs: [id], active: id, grow: 1 }); };
    }
    if (m && m.alone && allowed({ kind: 'col', side: m.side, atStart: m.side === 'right' }, id)) return () => newCol(id, m.side, m.side === 'right');
    // A module that comes first (Screen: the first tab of the right column, app-v4.md 6a).
    const fs = known.get(id)?.first;
    if (fs && hasDock(fs)) return () => { take(id); const g = layout[fs].cols[0].groups[0]; g.tabs.unshift(id); g.active = id; };
    const dg = where(id, clean(clone(defaults)));
    if (dg) {
      const sib = dg.g.tabs.filter((t) => t !== id).map((t) => where(t)).find(Boolean);
      if (sib) return () => tabInto(id, sib.side, sib.ci, sib.gi);
      const above = dg.c.groups.slice(0, dg.gi).flatMap((g) => g.tabs).map((t) => where(t)).find(Boolean);
      if (above) return () => openIn(id, above.side, above.ci, above.gi);
    }
    // A module's home dock (Log lives below); joining a group there as a tab never squeezes anything.
    const side = known.get(id)?.home || 'right';
    for (const s of [side, 'right', 'left', 'bottom']) {
      if (!hasDock(s)) continue;
      const c = layout[s].cols.length - 1, g = layout[s].cols[c].groups.length - 1;
      if (s === side) return () => tabInto(id, s, c, g);
      if (allowed({ kind: 'col', side, atStart: side === 'right' }, id)) return () => newCol(id, side, side === 'right');
      return () => tabInto(id, s, c, g);
    }
    return () => newCol(id, side, false);
  }

  function reveal(id, { focus = true } = {}) {
    if (!isOpen(id)) commit(home(id));
    else activate(id);
    const g = bodyOf(id).closest('.pn-group'), col = g?.closest('.pn-col');
    if (col) { const over = g.getBoundingClientRect().bottom - col.getBoundingClientRect().bottom; if (over > 0) col.scrollTop += over / zoomOf(); }
    if (focus) requestAnimationFrame(() => bodyOf(id).focus({ preventScroll: true }));
    onReveal?.(id);
  }

  // --- dragging a module by its header ---

  function pressTab(ev, id, grip, capture = true) {
    if (ev.button !== 0) return;
    if (capture) {
      ev.preventDefault();
      try { grip.setPointerCapture(ev.pointerId); } catch { /* synthetic events have no capture */ }
    }
    const x0 = ev.clientX, y0 = ev.clientY;
    drag = { id, moved: false, ghost: null, hint: null, edges: [], target: null, x0, y0 };
    const move = (m) => {
      if (!drag) return;
      if (!drag.moved && Math.hypot(m.clientX - x0, m.clientY - y0) < DRAG_START) return;
      if (!drag.moved) begin();
      const z = zoomOf();
      drag.ghost.style.transform = `translate(${(m.clientX + 12) / z}px, ${(m.clientY + 10) / z}px) rotate(-1.5deg)`;
      aim(m.clientX, m.clientY);
    };
    const up = () => {
      removeEventListener('pointermove', move, true); removeEventListener('pointerup', up, true); removeEventListener('pointercancel', cancel, true); removeEventListener('keydown', esc, true);
      if (drag?.moved) { finish(); setTimeout(() => { drag = null; }, 0); } else { drag = null; if (!known.get(id)?.fit || where(id)?.g.tabs.length > 1) activate(id, true); }
    };
    const cancel = () => { if (drag) drag.target = null; up(); };
    const esc = (k) => { if (k.key === 'Escape') { k.preventDefault(); k.stopPropagation(); cancel(); } };
    addEventListener('pointermove', move, true); addEventListener('pointerup', up, true); addEventListener('pointercancel', cancel, true); addEventListener('keydown', esc, true);
  }
  const label = (text, sub) => h('span', { class: 'pn-target-label' }, text, sub ? h('span', { class: 'pn-target-sub' }, sub) : null);
  const box = (node, r) => { const z = zoomOf(); Object.assign(node.style, { left: `${r.left / z}px`, top: `${r.top / z}px`, width: `${r.width / z}px`, height: `${r.height / z}px` }); };
  const refusedWhy = `The conversation needs ${MIN_MAIN} px`;
  function begin() {
    drag.moved = true;
    getSelection()?.removeAllRanges();
    const p = known.get(drag.id), n = p.badge?.() || '';
    drag.ghost = h('div', { class: 'pn-ghost', 'aria-hidden': 'true' }, h('span', null, p.title), n ? h('span', { class: 'pn-n' }, n) : null);
    drag.hint = h('div', { class: 'pn-target', 'aria-hidden': 'true', hidden: true });
    // The conversation's three edges, outlined for as long as the drag lasts; a refused one is greyed and says why.
    const r = mainSlot.getBoundingClientRect(), z = zoomOf(), e = 6 * z, w = 20 * z;
    const strips = [
      ['left', { kind: 'col', side: 'left', atStart: false }, { left: r.left + e, top: r.top + e, width: w, height: r.height - 2 * e }],
      ['right', { kind: 'col', side: 'right', atStart: true }, { left: r.right - e - w, top: r.top + e, width: w, height: r.height - 2 * e }],
      // The bottom strip is thinner, so it stays clear of the composer's 16 px gap.
      ['bottom', { kind: 'col', side: 'bottom', atStart: false }, { left: r.left + e + w + e, top: r.bottom - 4 * z - 10 * z, width: r.width - 4 * e - 2 * w, height: 10 * z }],
    ];
    drag.edges = strips.map(([side, t, rect]) => {
      const ok = allowed(t, drag.id);
      const strip = h('div', { class: `pn-edge${ok ? '' : ' refused'}`, 'aria-hidden': 'true', dataset: { side } });
      box(strip, rect);
      const nodes = [strip];
      if (!ok) {
        const tag = h('div', { class: 'pn-edge-label', 'aria-hidden': 'true' }, label(`${SIDE_WORD[side]} refused`, refusedWhy));
        const at = side === 'left' ? { left: rect.left + rect.width + 10 * z, top: r.top + r.height * 0.45 }
          : side === 'right' ? { left: rect.left - 236 * z, top: r.top + r.height * 0.45 } : { left: r.left + r.width / 2 - 110 * z, top: rect.top - 60 * z };
        box(tag, { ...at, width: 0, height: 0 });
        Object.assign(tag.style, { width: '', height: '' });
        nodes.push(tag);
      }
      return { side, nodes };
    });
    document.body.append(...drag.edges.flatMap((x) => x.nodes), drag.hint, drag.ghost);
    document.documentElement.classList.add('pn-dragging');
  }
  function aim(x, y) {
    const at = document.elementFromPoint(x, y);
    let t = null, rect = null, text = '';
    const grp = at?.closest?.('.pn-group');
    // The edge of what is under the pointer that the pointer is nearest decides: near the right
    // edge docks right, near the bottom docks below, and so on.
    const edge = (r, edges) => {
      const d = { left: (x - r.left) / r.width, right: (r.right - x) / r.width, up: (y - r.top) / r.height, down: (r.bottom - y) / r.height };
      return edges.reduce((a, b) => (d[b] < d[a] ? b : a));
    };
    const half = (r, dir) => ({ right: { left: r.left + r.width / 2, top: r.top, width: r.width / 2, height: r.height },
      left: { left: r.left, top: r.top, width: r.width / 2, height: r.height },
      down: { left: r.left, top: r.top + r.height / 2, width: r.width, height: r.height / 2 },
      up: { left: r.left, top: r.top, width: r.width, height: r.height / 2 } }[dir]);
    const inset = (r, n) => ({ left: r.left + n, top: r.top + n, width: r.width - 2 * n, height: r.height - 2 * n });
    if (grp) {
      const r = grp.getBoundingClientRect(), z = zoomOf();
      const side = grp.dataset.side, ci = +grp.dataset.ci, gi = +grp.dataset.gi;
      const g = layout[side].cols[ci]?.groups[gi];
      const name = known.get(g?.active)?.title || '';
      const cx = (x - r.left) / r.width, cy = (y - r.top) / r.height;
      // The header, or the middle of a module: join it as a tab. Its edges: split beside it.
      if (y - r.top < HEAD * z || (cx > 0.3 && cx < 0.7 && cy > 0.3 && cy < 0.7)) {
        if (g && !g.tabs.includes(drag.id)) { t = { kind: 'tab', side, ci, gi }; rect = inset(r, 6 * z); text = `Add as a tab beside ${name}`; }
      } else {
        const dir = edge(r, ['left', 'right', 'up', 'down']);
        t = { kind: 'split', side, ci, gi, dir };
        const w = where(drag.id);
        if (w && w.g === g && g.tabs.length === 1) t = null;     // beside itself changes nothing
        rect = inset(half(r, dir), 6 * z);
        text = { left: `Dock left of ${name}`, right: `Dock right of ${name}`, up: `Dock above ${name}`, down: `Dock below ${name}` }[dir];
      }
    } else if (at?.closest?.('.pn-mainwrap') || at?.closest?.('.pn-root')) {
      const r = mainSlot.getBoundingClientRect(), z = zoomOf();
      const dir = edge(r, ['left', 'right', 'down']);
      const wide = Math.min(DEF_SIZE.left * z, r.width * 0.4), tall = Math.min(DEF_SIZE.bottom * z, r.height * 0.4);
      if (dir === 'down') { t = { kind: 'col', side: 'bottom', atStart: false }; rect = { left: r.left, top: r.bottom - tall, width: r.width, height: tall }; text = 'Dock below the conversation'; }
      else if (dir === 'left') { t = { kind: 'col', side: 'left', atStart: false }; rect = { left: r.left, top: r.top, width: wide, height: r.height }; text = 'Dock left of the conversation'; }
      else { t = { kind: 'col', side: 'right', atStart: true }; rect = { left: r.right - wide, top: r.top, width: wide, height: r.height }; text = 'Dock right of the conversation'; }
      rect = inset(rect, 6 * z);
    }
    if (t) t.refused = !allowed(t, drag.id);
    const same = drag.target && t && JSON.stringify(drag.target) === JSON.stringify(t);
    drag.target = t;
    // The edge strip under an active target makes way for it; a refused edge stays the greyed strip
    // with its reason (no outline promises a drop that will not happen).
    const greyEdge = !!t && t.kind === 'col' && t.refused;
    for (const e of drag.edges) {
      const mine = !!t && t.kind === 'col' && t.side === e.side;
      for (const n of e.nodes) { n.hidden = mine && !greyEdge; n.classList.toggle('hot', mine && greyEdge); }
    }
    drag.hint.hidden = !t || greyEdge;
    if (!t || greyEdge) return;
    box(drag.hint, rect);
    if (same) return;
    drag.hint.classList.toggle('refused', t.refused);
    clear(drag.hint, t.refused ? label(`${t.kind === 'col' ? SIDE_WORD[t.side] : text} refused`, refusedWhy) : label(text));
  }
  function finish() {
    const t = drag.target, id = drag.id;
    drag.ghost?.remove(); drag.hint?.remove();
    for (const e of drag.edges) for (const n of e.nodes) n.remove();
    document.documentElement.classList.remove('pn-dragging');
    if (!t || t.refused) return;
    commit(() => { place(t, id); if (known.get(id)?.wide && where(id)?.side !== 'right') wideGone(); });
  }

  // --- splitters: on an 8 px grid, never squeezing the conversation or a module ---

  function splitter(side) {
    const across = side !== 'bottom';
    const s = h('div', { class: `pn-split pn-split-${side}`, role: 'separator', tabindex: '0', 'aria-orientation': across ? 'vertical' : 'horizontal',
      'aria-label': { left: 'Resize the modules on the left', right: 'Resize the modules on the right', bottom: 'Resize the modules below' }[side], title: 'Drag to resize; double-click to reset' });
    const apply = (px) => {
      const z = zoomOf();
      let lo, hi;
      if (across) {
        const other = side === 'left' ? 'right' : 'left';
        const otherW = hasDock(other) ? parseFloat(root.style.getPropertyValue(`--pn-${other}`)) || want(layout, other) : 0;
        lo = need(layout, side);
        hi = rootWidth() - MIN_MAIN - otherW - gaps(layout);
      } else {
        lo = MIN_BOTTOM;
        hi = mainWrap.getBoundingClientRect().height / z - 200;
      }
      layout[side].size = Math.max(lo, Math.min(snap(px), Math.floor(hi / GRID) * GRID));
      fit();
      s.setAttribute('aria-valuenow', String(layout[side].size));
    };
    s.addEventListener('pointerdown', (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault(); s.setPointerCapture(ev.pointerId);
      const start = across ? ev.clientX : ev.clientY, size0 = parseFloat(root.style.getPropertyValue(`--pn-${side}`)) || layout[side].size;
      const sign = side === 'left' ? 1 : -1;
      document.documentElement.classList.add('pn-resizing');
      const mv = (m) => apply(size0 + sign * ((across ? m.clientX : m.clientY) - start) / zoomOf());
      const up = () => { s.removeEventListener('pointermove', mv); document.documentElement.classList.remove('pn-resizing'); keep(); };
      s.addEventListener('pointermove', mv);
      s.addEventListener('pointerup', up, { once: true }); s.addEventListener('pointercancel', up, { once: true });
    });
    s.addEventListener('dblclick', () => { apply(DEF_SIZE[side]); keep(); });
    s.addEventListener('keydown', (ev) => {
      const step = ev.shiftKey ? 8 * GRID : GRID;
      const grow = side === 'right' ? { ArrowLeft: step, ArrowRight: -step } : side === 'left' ? { ArrowLeft: -step, ArrowRight: step } : { ArrowUp: step, ArrowDown: -step };
      if (!(ev.key in grow)) return;
      ev.preventDefault(); apply(layout[side].size + grow[ev.key]); keep();
    });
    return s;
  }

  /** Between two columns (kind 'col') or two groups in a column (kind 'group'). */
  function lineSplitter(side, kind, ci, gi = 0) {
    const across = kind === 'col';               // columns sit side by side: a vertical line
    const least = across ? MIN_MODULE : MIN_GROUP;
    const s = h('div', { class: `pn-gsplit pn-gsplit-${across ? 'row' : 'col'}`, role: 'separator', tabindex: '0', 'aria-orientation': across ? 'vertical' : 'horizontal', 'aria-label': 'Resize these two' });
    const pair = () => (across ? [layout[side].cols[ci - 1], layout[side].cols[ci]] : [layout[side].cols[ci].groups[gi - 1], layout[side].cols[ci].groups[gi]]);
    const nodes = () => [s.previousElementSibling, s.nextElementSibling];
    const along = across ? 'width' : 'height';
    /** Group a takes `pa` px of the two (on the grid, each keeping its least). */
    const setA = (pa, total) => {
      const [ga, gb] = pair(), sum = ga.grow + gb.grow;
      const p = Math.min(Math.max(least, snap(pa)), total - least);
      ga.grow = sum * p / total; gb.grow = sum - ga.grow;
      const [a, b] = nodes();
      a.style.flexGrow = ga.grow; b.style.flexGrow = gb.grow;
    };
    const sizes = () => { const z = zoomOf(), [a, b] = nodes(); const ra = a.getBoundingClientRect()[along] / z, rb = b.getBoundingClientRect()[along] / z; return [ra, ra + rb]; };
    s.addEventListener('pointerdown', (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault(); s.setPointerCapture(ev.pointerId);
      const pos = across ? 'clientX' : 'clientY';
      const [pa0, total] = sizes(), start = ev[pos];
      document.documentElement.classList.add('pn-resizing');
      const mv = (m) => setA(pa0 + (m[pos] - start) / zoomOf(), total);
      const up = () => { s.removeEventListener('pointermove', mv); document.documentElement.classList.remove('pn-resizing'); keep(); };
      s.addEventListener('pointermove', mv);
      s.addEventListener('pointerup', up, { once: true }); s.addEventListener('pointercancel', up, { once: true });
    });
    s.addEventListener('keydown', (ev) => {
      const dir = { ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1 }[ev.key];
      if (!dir) return;
      ev.preventDefault();
      const [pa, total] = sizes();
      setA(pa + dir * (ev.shiftKey ? 8 * GRID : GRID), total); keep();
    });
    return s;
  }

  build();
  return {
    root, reveal, isOpen, reset, close,
    /** Shows a hidden module, or hides a shown one (the Layout menu, Ctrl+1…5). */
    toggle(id) { if (isOpen(id)) close(id); else reveal(id, { focus: false }); },
    /** Whether a drop target would be refused now (for tests): { kind: 'col', side } and so on. */
    refuses: (t, id) => !allowed(t, id),
    /** True when id sits in a dock folded away because the window is too narrow for it. */
    isFolded: (id) => { const w = where(id); return !!w && !!folded[w.side]; },
    /** A layout read after the panes were built (the server's ui.layout): shown, not saved again. */
    adopt(l) { const c = clean(l); if (c) { layout = c; build(); onLayout?.(); } },
    shown: shownIds,
    refresh(id) { for (const x of shownIds()) if (!id || x === id) paint(x); if (id && !shownIds().includes(id)) heads(id); },
    rebuild: build,
    body: bodyOf,
    /** The layout, for tests. */
    layout: () => clone(layout),
    /** What the docks measure now (CSS px), for tests and the screenshots. */
    measure: () => {
      const z = zoomOf(), w = (n) => (n ? Math.round(n.getBoundingClientRect().width / z) : 0);
      return { conversation: w(mainSlot), left: w(root.querySelector(':scope > .pn-left')), right: w(root.querySelector(':scope > .pn-right')), root: w(root) };
    },
  };
}
