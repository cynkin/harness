// Panes (docs/designs/app.md, "Panes"): a main pane that is always shown, and two docks (right of
// it, below it). A dock is a row of columns; a column is a stack of groups; a group holds tabs.
// The tab strip shows icons only; the open tab's name heads its pane (like Claude Code). A tab
// drags by its grip: on a tab strip it joins that group; anywhere else the drag's direction
// decides: right or left makes a new column beside the group (or the task), down or up stacks
// it under or over the group. Splitters resize; the layout is remembered and can be reset.
//
// layout = { right: { size, cols: [{ grow, groups: [{ tabs: [id…], active, grow }] }] }, bottom: {…} }
import { h, clear } from '../dom.js';
import { icon } from '../icons.js';
import { load, save } from '../store.js';
import { createMenu } from './menu.js';
import { zoomOf } from './pop.js';

const DRAG_START = 5;            // pixels before a press on a grip becomes a drag
const MIN_MAIN = 360, MIN_DOCK = 220, MIN_GROUP = 120;

export function createPanes({ main, panes, render, defaults, storeKey = 'cuse.panes', onLayout }) {
  const known = new Map(panes.map((p) => [p.id, p]));
  const bodies = new Map();
  const SIDES = ['right', 'bottom'];
  const DEF_SIZE = { right: 400, bottom: 260 };
  let layout = clean(load(storeKey, null)) || clean(clone(defaults));
  const root = h('div', { class: 'pn-root' });
  const mainWrap = h('div', { class: 'pn-mainwrap' });
  const mainSlot = h('div', { class: 'pn-main' }, main);
  let drag = null;

  function clone(x) { return JSON.parse(JSON.stringify(x)); }
  /** A layout from storage or the defaults, in the columns form; older forms are converted. */
  function clean(l) {
    if (!l || typeof l !== 'object') return null;
    const seen = new Set();
    const group = (g) => ({ tabs: (g?.tabs || []).filter((t) => known.has(t) && !seen.has(t) && seen.add(t)), active: g?.active, grow: +g?.grow || 1 });
    const out = {};
    for (const side of SIDES) {
      const d = l[side] && typeof l[side] === 'object' ? l[side] : {};
      let cols;
      if (Array.isArray(d.cols)) cols = d.cols.map((c) => ({ grow: +c?.grow || 1, groups: (c?.groups || []).map(group) }));
      else {
        // The older form: groups and one direction for the whole dock.
        const gs = (Array.isArray(d.groups) ? d.groups : []).map(group);
        const row = d.dir ? d.dir === 'row' : side === 'bottom';
        cols = row ? gs.map((g) => ({ grow: g.grow, groups: [{ ...g, grow: 1 }] })) : [{ grow: 1, groups: gs }];
      }
      for (const c of cols) {
        c.groups = c.groups.filter((g) => g.tabs.length);
        for (const g of c.groups) if (!g.tabs.includes(g.active)) g.active = g.tabs[0];
      }
      out[side] = { size: +d.size || DEF_SIZE[side], cols: cols.filter((c) => c.groups.length) };
    }
    return out;
  }
  function keep() { save(storeKey, layout); onLayout?.(); }
  function bodyOf(id) {
    if (!bodies.has(id)) bodies.set(id, h('div', { class: 'pn-pane', role: 'tabpanel', id: `pn-${id}`, tabindex: '-1', 'aria-label': known.get(id)?.title || id }));
    return bodies.get(id);
  }
  function where(id) {
    for (const side of SIDES) {
      const cols = layout[side].cols;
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
  const hasDock = (side) => layout[side].cols.length > 0;

  // --- building ---

  const calm = () => document.documentElement.classList.contains('reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;
  let before = { right: hasDock('right'), bottom: hasDock('bottom'), shown: new Set() };
  function build() {
    const focusId = document.activeElement?.closest?.('.pn-tab')?.dataset.id;
    // The main pane is never taken out of the page: that would reset the chat's scroll.
    if (mainSlot.parentNode !== mainWrap) mainWrap.prepend(mainSlot);
    for (const n of [...mainWrap.children]) if (n !== mainSlot) n.remove();
    const b = hasDock('bottom') ? dock('bottom') : null;
    if (b) mainWrap.append(splitter('bottom'), b);
    if (mainWrap.parentNode !== root) root.prepend(mainWrap);
    for (const n of [...root.children]) if (n !== mainWrap) n.remove();
    const r = hasDock('right') ? dock('right') : null;
    if (r) root.append(splitter('right'), r);
    if (!calm()) {
      if (r && !before.right) r.classList.add('pn-enter');
      if (b && !before.bottom) b.classList.add('pn-enter');
      for (const id of shownIds()) if (!before.shown.has(id)) bodyOf(id).closest('.pn-body')?.classList.add('pn-fade');
    }
    before = { right: !!r, bottom: !!b, shown: new Set(shownIds()) };
    root.style.setProperty('--pn-right', `${layout.right.size}px`);
    root.style.setProperty('--pn-bottom', `${layout.bottom.size}px`);
    for (const id of shownIds()) render(id, bodyOf(id));
    if (focusId) root.querySelector(`.pn-tab[data-id="${CSS.escape(focusId)}"] .pn-tab-btn`)?.focus();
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

  function group(side, ci, gi, g) {
    const bar = h('div', { class: 'pn-bar', role: 'tablist', 'aria-label': side === 'right' ? 'Panes on the right' : 'Panes below' });
    for (const id of g.tabs) {
      const p = known.get(id), on = id === g.active;
      const badge = p.badge?.();
      const btn = h('button', {
        class: 'pn-tab-btn', type: 'button', role: 'tab', 'aria-selected': String(on), 'aria-controls': `pn-${id}`, tabindex: on ? '0' : '-1',
        'aria-label': p.title, title: p.key ? `${p.title} (${p.key})` : p.title,
      }, p.icon ? icon(p.icon) : h('span', null, p.short || p.title), badge ? h('span', { class: 'pn-badge num' }, badge) : null);
      btn.addEventListener('click', () => { if (!drag?.moved) activate(id); });
      // The icon itself drags too: a press that moves 5 px is a drag, one that does not is a click.
      btn.addEventListener('pointerdown', (ev) => pressTab(ev, id, btn, false));
      btn.addEventListener('keydown', (ev) => tabKeys(ev, id));
      const grip = h('span', { class: 'pn-grip', 'aria-hidden': 'true', title: `Drag ${p.title}: onto a tab strip to join it, or right, left, up or down to dock it there` }, '⋮');
      grip.addEventListener('pointerdown', (ev) => pressTab(ev, id, grip));
      bar.append(h('div', { class: `pn-tab${on ? ' on' : ''}`, dataset: { id } }, grip, btn));
    }
    bar.append(h('span', { class: 'pn-bar-fill' }), addMenu(side, ci, gi, g));
    const p = known.get(g.active);
    const head = h('div', { class: 'pn-head' }, h('span', { class: 'pn-head-name' }, p.title),
      h('button', { class: 'pn-x', type: 'button', 'aria-label': `Close ${p.title}`, title: `Close ${p.title}`, onclick: () => close(g.active) }, icon('x')));
    const body = h('div', { class: 'pn-body' }, bodyOf(g.active));
    return h('section', { class: 'pn-group', dataset: { side, ci: String(ci), gi: String(gi) }, style: `flex-grow:${g.grow}` }, bar, head, body);
  }

  function addMenu(side, ci, gi, g) {
    const closed = panes.filter((p) => !isOpen(p.id));
    const a = known.get(g.active).title;
    const items = [
      ...closed.map((p) => [`Show ${p.title}`, () => openIn(p.id, side, ci, gi), '', p.key ? { kbd: p.key } : {}]),
      closed.length ? '-' : null,
      side === 'bottom' ? [`Move ${a} to the right`, () => moveSide(g.active, 'right')] : [`Move ${a} below the task`, () => moveSide(g.active, 'bottom')],
      g.tabs.length > 1 ? [`Put ${a} beside this group`, () => splitAt(g.active, side, ci, gi, 'right')] : null,
      g.tabs.length > 1 ? [`Put ${a} under this group`, () => splitAt(g.active, side, ci, gi, 'down')] : null,
      '-',
      ['Reset layout', () => reset()],
    ];
    return createMenu('Add or arrange panes', items, { iconOnly: true, icon: 'plus', title: 'Show a pane, move it, or reset the layout', align: 'end' });
  }

  // --- changes (each finds its target again after the tab leaves, so indexes never go stale) ---

  function activate(id, focus = false) {
    const w = where(id);
    if (!w) return;
    if (w.g.active !== id) { w.g.active = id; keep(); build(); }
    if (focus) requestAnimationFrame(() => root.querySelector(`.pn-tab[data-id="${CSS.escape(id)}"] .pn-tab-btn`)?.focus());
  }
  function take(id) {
    const w = where(id);
    if (!w) return;
    w.g.tabs.splice(w.g.tabs.indexOf(id), 1);
    if (w.g.active === id) w.g.active = w.g.tabs[Math.max(0, Math.min(w.g.tabs.length - 1, 0))];
    if (!w.g.tabs.length) w.c.groups.splice(w.gi, 1);
    if (!w.c.groups.length) layout[w.side].cols.splice(w.ci, 1);
  }
  const ref = (side, ci, gi) => { const c = layout[side].cols[ci]; return { c, g: c?.groups[gi] }; };
  function openIn(id, side, ci, gi, index = null) {
    const t = ref(side, ci, gi);
    take(id);
    const cols = layout[side].cols;
    let g = t.g && cols.includes(t.c) && t.c.groups.includes(t.g) ? t.g : null;
    if (!g) {
      if (!cols.length) cols.push({ grow: 1, groups: [] });
      const c = cols[0];
      if (!c.groups.length) c.groups.push({ tabs: [], active: id, grow: 1 });
      g = c.groups[0];
    }
    g.tabs.splice(index == null ? g.tabs.length : Math.min(Math.max(0, index), g.tabs.length), 0, id);
    g.active = id;
    keep(); build();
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
      if (side === 'right' && cols.length > 1) layout.right.size = Math.max(layout.right.size, 280 * cols.length);
    } else {
      if (c < 0) { cols.push({ grow: 1, groups: [fresh] }); }
      else {
        let g = t.c.groups.indexOf(t.g);
        if (g < 0) g = dir === 'up' ? 0 : t.c.groups.length;
        else if (dir === 'down') g += 1;
        t.c.groups.splice(g, 0, fresh);
      }
    }
    keep(); build();
  }
  /** A new column at the start or end of a dock (from a drop over the task). */
  function newCol(id, side, atStart) {
    take(id);
    const cols = layout[side].cols;
    cols.splice(atStart ? 0 : cols.length, 0, { grow: 1, groups: [{ tabs: [id], active: id, grow: 1 }] });
    if (side === 'right' && cols.length > 1) layout.right.size = Math.max(layout.right.size, 280 * cols.length);
    keep(); build();
  }
  function moveSide(id, side) {
    if (hasDock(side)) { const c = layout[side].cols.length - 1; openIn(id, side, c, layout[side].cols[c].groups.length - 1); }
    else newCol(id, side, false);
  }
  function close(id) {
    const w = where(id);
    if (!w) return;
    const last = w.g.tabs.length === 1;
    const node = last ? root.querySelector(`.pn-group[data-side="${w.side}"][data-ci="${w.ci}"][data-gi="${w.gi}"]`) : null;
    const done = () => { take(id); keep(); build(); };
    if (!node || calm()) return done();
    node.classList.add('pn-leave');
    let ended = false;
    const end = () => { if (!ended) { ended = true; done(); } };
    node.addEventListener('animationend', end, { once: true });
    setTimeout(end, 260);
  }
  function reset() { layout = clean(clone(defaults)); keep(); build(); }

  function reveal(id, { focus = true } = {}) {
    if (!isOpen(id)) {
      const side = hasDock('right') || !hasDock('bottom') ? 'right' : 'bottom';
      openIn(id, side, 0, 0);
    } else activate(id);
    if (focus) requestAnimationFrame(() => bodyOf(id).focus({ preventScroll: true }));
  }

  function tabKeys(ev, id) {
    const w = where(id);
    if (!w) return;
    const tabs = w.g.tabs, i = tabs.indexOf(id);
    let to = null;
    if (ev.key === 'ArrowRight') to = tabs[(i + 1) % tabs.length];
    else if (ev.key === 'ArrowLeft') to = tabs[(i - 1 + tabs.length) % tabs.length];
    else if (ev.key === 'Home') to = tabs[0];
    else if (ev.key === 'End') to = tabs[tabs.length - 1];
    else if (ev.key === 'Delete') { ev.preventDefault(); close(id); return; }
    if (!to) return;
    ev.preventDefault();
    activate(to, true);
  }

  // --- dragging a tab by its grip ---

  function pressTab(ev, id, grip, capture = true) {
    if (ev.button !== 0) return;
    if (capture) {
      ev.preventDefault();
      try { grip.setPointerCapture(ev.pointerId); } catch { /* synthetic events have no capture */ }
    }
    const x0 = ev.clientX, y0 = ev.clientY;
    drag = { id, moved: false, ghost: null, hint: null, target: null, x0, y0 };
    const move = (m) => {
      if (!drag) return;
      if (!drag.moved && Math.hypot(m.clientX - x0, m.clientY - y0) < DRAG_START) return;
      if (!drag.moved) begin();
      const z = zoomOf();
      drag.ghost.style.transform = `translate(${(m.clientX + 12) / z}px, ${(m.clientY + 10) / z}px)`;
      aim(m.clientX, m.clientY);
    };
    const up = () => {
      removeEventListener('pointermove', move, true); removeEventListener('pointerup', up, true); removeEventListener('pointercancel', cancel, true); removeEventListener('keydown', esc, true);
      if (drag?.moved) { finish(); setTimeout(() => { drag = null; }, 0); } else drag = null;
    };
    const cancel = () => { if (drag) drag.target = null; up(); };
    const esc = (k) => { if (k.key === 'Escape') { k.preventDefault(); k.stopPropagation(); cancel(); } };
    addEventListener('pointermove', move, true); addEventListener('pointerup', up, true); addEventListener('pointercancel', cancel, true); addEventListener('keydown', esc, true);
  }
  function begin() {
    drag.moved = true;
    getSelection()?.removeAllRanges();
    const p = known.get(drag.id);
    drag.ghost = h('div', { class: 'pn-ghost', 'aria-hidden': 'true' }, p.icon ? icon(p.icon) : null, h('span', null, p.title));
    drag.hint = h('div', { class: 'pn-hint', 'aria-hidden': 'true', hidden: true });
    document.body.append(drag.ghost, drag.hint);
    document.documentElement.classList.add('pn-dragging');
  }
  function aim(x, y) {
    const at = document.elementFromPoint(x, y);
    let t = null, rect = null;
    const bar = at?.closest?.('.pn-bar');
    const grp = at?.closest?.('.pn-group');
    if (bar && grp) {
      // On a tab strip: join that group, at the gap nearest the pointer.
      const side = grp.dataset.side, ci = +grp.dataset.ci, gi = +grp.dataset.gi;
      const tabs = [...bar.querySelectorAll('.pn-tab')];
      let index = tabs.length;
      for (let i = 0; i < tabs.length; i++) { const r = tabs[i].getBoundingClientRect(); if (x < r.left + r.width / 2) { index = i; break; } }
      const r0 = (tabs[index] || tabs[tabs.length - 1] || bar).getBoundingClientRect();
      const lx = tabs[index] ? r0.left : r0.right;
      t = { kind: 'into', side, ci, gi, index };
      rect = { left: lx - 1, top: r0.top + 4, width: 3, height: r0.height - 8 };
    } else {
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
      if (grp) {
        const r = grp.getBoundingClientRect();
        const dir = edge(r, ['left', 'right', 'up', 'down']);
        t = { kind: 'split', side: grp.dataset.side, ci: +grp.dataset.ci, gi: +grp.dataset.gi, dir };
        rect = half(r, dir);
      } else if (at?.closest?.('.pn-mainwrap') || at?.closest?.('.pn-root')) {
        const r = mainSlot.getBoundingClientRect();
        const dir = edge(r, ['left', 'right', 'down']);
        if (dir === 'down') { t = { kind: 'col', side: 'bottom', atStart: false }; rect = { left: r.left, top: r.top + r.height * 0.6, width: r.width, height: r.height * 0.4 }; }
        else if (dir === 'left') { t = { kind: 'col', side: 'right', atStart: true }; rect = { left: r.left, top: r.top, width: r.width * 0.4, height: r.height }; }
        else { t = { kind: 'col', side: 'right', atStart: false }; rect = { left: r.left + r.width * 0.6, top: r.top, width: r.width * 0.4, height: r.height }; }
      }
    }
    drag.target = t;
    drag.hint.hidden = !rect;
    const z = zoomOf();
    if (rect) Object.assign(drag.hint.style, { left: `${rect.left / z}px`, top: `${rect.top / z}px`, width: `${rect.width / z}px`, height: `${rect.height / z}px` });
  }
  function finish() {
    const t = drag.target, id = drag.id;
    drag.ghost?.remove(); drag.hint?.remove();
    document.documentElement.classList.remove('pn-dragging');
    if (!t) return;
    if (t.kind === 'col') return newCol(id, t.side, t.atStart);
    if (t.kind === 'split') return splitAt(id, t.side, t.ci, t.gi, t.dir);
    // Into a group: within the same group the index counts the tab itself, so step past it.
    const w = where(id);
    const tg = ref(t.side, t.ci, t.gi).g;
    let index = t.index;
    if (w && w.g === tg && w.g.tabs.indexOf(id) < index) index--;
    openIn(id, t.side, t.ci, t.gi, index);
  }

  // --- splitters ---

  function splitter(side) {
    const s = h('div', { class: `pn-split pn-split-${side}`, role: 'separator', tabindex: '0', 'aria-orientation': side === 'right' ? 'vertical' : 'horizontal',
      'aria-label': side === 'right' ? 'Resize the panes on the right' : 'Resize the panes below', title: 'Drag to resize; double-click to reset' });
    const apply = (px) => {
      const box = root.getBoundingClientRect(), z = zoomOf();
      const max = side === 'right' ? box.width / z - MIN_MAIN : box.height / z - 160;
      layout[side].size = Math.round(Math.min(Math.max(MIN_DOCK, px), Math.max(MIN_DOCK, max)));
      root.style.setProperty(`--pn-${side}`, `${layout[side].size}px`);
      s.setAttribute('aria-valuenow', String(layout[side].size));
    };
    s.addEventListener('pointerdown', (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault(); s.setPointerCapture(ev.pointerId);
      const start = side === 'right' ? ev.clientX : ev.clientY, size0 = layout[side].size;
      document.documentElement.classList.add('pn-resizing');
      const mv = (m) => apply(size0 - ((side === 'right' ? m.clientX : m.clientY) - start) / zoomOf());
      const up = () => { s.removeEventListener('pointermove', mv); document.documentElement.classList.remove('pn-resizing'); keep(); };
      s.addEventListener('pointermove', mv);
      s.addEventListener('pointerup', up, { once: true }); s.addEventListener('pointercancel', up, { once: true });
    });
    s.addEventListener('dblclick', () => { apply(DEF_SIZE[side]); keep(); });
    s.addEventListener('keydown', (ev) => {
      const step = ev.shiftKey ? 64 : 16;
      const grow = side === 'right' ? { ArrowLeft: step, ArrowRight: -step } : { ArrowUp: step, ArrowDown: -step };
      if (!(ev.key in grow)) return;
      ev.preventDefault(); apply(layout[side].size + grow[ev.key]); keep();
    });
    return s;
  }

  /** Between two columns (kind 'col') or two groups in a column (kind 'group'). */
  function lineSplitter(side, kind, ci, gi = 0) {
    const across = kind === 'col';               // columns sit side by side: a vertical line
    const s = h('div', { class: `pn-gsplit pn-gsplit-${across ? 'row' : 'col'}`, role: 'separator', tabindex: '0', 'aria-orientation': across ? 'vertical' : 'horizontal', 'aria-label': 'Resize these two' });
    const pair = () => (across ? [layout[side].cols[ci - 1], layout[side].cols[ci]] : [layout[side].cols[ci].groups[gi - 1], layout[side].cols[ci].groups[gi]]);
    s.addEventListener('pointerdown', (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault(); s.setPointerCapture(ev.pointerId);
      const a = s.previousElementSibling, b = s.nextElementSibling;
      const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
      const along = across ? 'width' : 'height', pos = across ? 'clientX' : 'clientY';
      const total = ra[along] + rb[along], start = ev[pos];
      const [ga, gb] = pair(), sum = ga.grow + gb.grow;
      const mv = (m) => {
        const pa = Math.min(Math.max(MIN_GROUP, ra[along] + m[pos] - start), total - MIN_GROUP);
        ga.grow = sum * pa / total; gb.grow = sum - ga.grow;
        a.style.flexGrow = ga.grow; b.style.flexGrow = gb.grow;
      };
      const up = () => { s.removeEventListener('pointermove', mv); keep(); };
      s.addEventListener('pointermove', mv);
      s.addEventListener('pointerup', up, { once: true });
    });
    s.addEventListener('keydown', (ev) => {
      const dir = { ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1 }[ev.key];
      if (!dir) return;
      ev.preventDefault();
      const [ga, gb] = pair(), d = 0.1 * dir * (ga.grow + gb.grow);
      if (ga.grow + d < 0.2 || gb.grow - d < 0.2) return;
      ga.grow += d; gb.grow -= d; keep(); build();
    });
    return s;
  }

  build();
  return {
    root, reveal, isOpen, reset, close,
    shown: shownIds,
    refresh(id) { for (const x of shownIds()) if (!id || x === id) render(x, bodyOf(x)); },
    rebuild: build,
    body: bodyOf,
    /** The layout, for tests. */
    layout: () => clone(layout),
  };
}
