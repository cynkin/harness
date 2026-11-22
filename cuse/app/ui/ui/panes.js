// Panes (docs/designs/app-v3.md, "Panes, Markdown and quieter states"): a main pane that is
// always shown, and docks to its right and below it holding groups of tabbed panes. Tabs drag to
// reorder, to another group, or to an edge to make a split; splitters drag; tabs close and come
// back from the group's "+" menu; the layout is remembered and can be reset.
//
// layout = { right: { size, groups: [{ tabs: [id…], active, grow }] }, bottom: { … } }
import { h, clear } from '../dom.js';
import { icon } from '../icons.js';
import { load, save } from '../store.js';
import { createMenu } from './menu.js';
import { zoomOf } from './pop.js';

const DRAG_START = 5;            // pixels before a press on a tab becomes a drag
const MIN_MAIN = 360, MIN_DOCK = 220, MIN_GROUP = 120;

/**
 * panes: [{ id, title, key? }] in their default order. render(id, body) fills a pane's body when
 * it is shown or refreshed. main: the element of the main pane. defaults: a layout.
 */
export function createPanes({ main, panes, render, defaults, storeKey = 'cuse.panes', onLayout }) {
  const known = new Map(panes.map((p) => [p.id, p]));
  const bodies = new Map();                 // id -> its body element, moved between groups as needed
  let layout = clean(load(storeKey, null)) || clone(defaults);
  const root = h('div', { class: 'pn-root' });
  const mainWrap = h('div', { class: 'pn-mainwrap' });
  const mainSlot = h('div', { class: 'pn-main' }, main);
  let drag = null;

  function clone(x) { return JSON.parse(JSON.stringify(x)); }
  function clean(l) {
    if (!l || typeof l !== 'object') return null;
    const seen = new Set();
    for (const side of ['right', 'bottom']) {
      const d = l[side] = l[side] && typeof l[side] === 'object' ? l[side] : { size: side === 'right' ? 420 : 260, groups: [] };
      d.size = +d.size || (side === 'right' ? 420 : 260);
      // How the dock lays out its groups: 'col' stacks them, 'row' puts them side by side.
      d.dir = d.dir === 'row' || d.dir === 'col' ? d.dir : (side === 'right' ? 'col' : 'row');
      d.groups = (Array.isArray(d.groups) ? d.groups : []).map((g) => ({
        tabs: (g.tabs || []).filter((t) => known.has(t) && !seen.has(t) && seen.add(t)),
        active: g.active, grow: +g.grow || 1,
      })).filter((g) => g.tabs.length);
      for (const g of d.groups) if (!g.tabs.includes(g.active)) g.active = g.tabs[0];
    }
    return l;
  }
  function keep() { save(storeKey, layout); onLayout?.(); }
  function bodyOf(id) {
    if (!bodies.has(id)) bodies.set(id, h('div', { class: 'pn-pane', role: 'tabpanel', id: `pn-${id}`, tabindex: '-1', 'aria-label': known.get(id)?.title || id }));
    return bodies.get(id);
  }
  function where(id) {
    for (const side of ['right', 'bottom']) {
      const gi = layout[side].groups.findIndex((g) => g.tabs.includes(id));
      if (gi >= 0) return { side, gi, g: layout[side].groups[gi] };
    }
    return null;
  }
  const isOpen = (id) => !!where(id);
  const shownIds = () => ['right', 'bottom'].flatMap((s) => layout[s].groups.map((g) => g.active));

  // --- building ---

  // Open and close animate (a dock slides in or out, a new group or tab fades in); none when
  // the person asked for less motion (the CSS drops the animations then too).
  const calm = () => document.documentElement.classList.contains('reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;
  let before = { right: layout.right.groups.length, bottom: layout.bottom.groups.length, shown: new Set() };
  function build() {
    const focusId = document.activeElement?.closest?.('.pn-tab')?.dataset.id;
    clear(mainWrap, mainSlot);
    const b = layout.bottom.groups.length ? dock('bottom') : null;
    if (b) mainWrap.append(splitter('bottom'), b);
    clear(root, mainWrap);
    const r = layout.right.groups.length ? dock('right') : null;
    if (r) root.append(splitter('right'), r);
    if (!calm()) {
      if (r && !before.right) r.classList.add('pn-enter');
      if (b && !before.bottom) b.classList.add('pn-enter');
      for (const id of shownIds()) if (!before.shown.has(id) && (r?.contains(bodyOf(id)) || b?.contains(bodyOf(id)))) bodyOf(id).closest('.pn-body')?.classList.add('pn-fade');
    }
    before = { right: layout.right.groups.length, bottom: layout.bottom.groups.length, shown: new Set(shownIds()) };
    root.style.setProperty('--pn-right', `${layout.right.size}px`);
    root.style.setProperty('--pn-bottom', `${layout.bottom.size}px`);
    for (const id of shownIds()) render(id, bodyOf(id));
    if (focusId) root.querySelector(`.pn-tab[data-id="${CSS.escape(focusId)}"] .pn-tab-btn`)?.focus();
  }

  function dock(side) {
    const d = layout[side];
    // Several groups stacked on the right: each takes the height of its content and the column
    // scrolls once, with no scrollbar inside a pane.
    const stacked = d.dir === 'col' && d.groups.length > 1;
    const el = h('div', { class: `pn-dock pn-${side} pn-${d.dir}${stacked ? ' pn-stacked' : ''}` });
    d.groups.forEach((g, gi) => {
      if (gi && !stacked) el.append(groupSplitter(side, gi));
      el.append(group(side, gi, g));
    });
    return el;
  }

  function group(side, gi, g) {
    const bar = h('div', { class: 'pn-bar', role: 'tablist', 'aria-label': side === 'right' ? 'Panes on the right' : 'Panes below' });
    for (const id of g.tabs) {
      const p = known.get(id), on = id === g.active;
      const btn = h('button', {
        class: 'pn-tab-btn', type: 'button', role: 'tab', 'aria-selected': String(on), 'aria-controls': `pn-${id}`, tabindex: on ? '0' : '-1',
        title: p.key ? `${p.title} (${p.key})` : p.title,
      }, p.icon ? icon(p.icon) : null, h('span', { class: 'pn-tab-name' }, p.short || p.title), p.badge?.() ? h('span', { class: 'pn-badge num' }, p.badge()) : null);
      btn.addEventListener('pointerdown', (ev) => pressTab(ev, id));
      btn.addEventListener('click', () => { if (!drag?.moved) activate(id); });
      btn.addEventListener('keydown', (ev) => tabKeys(ev, side, gi, id));
      bar.append(h('div', { class: `pn-tab${on ? ' on' : ''}`, dataset: { id } }, btn,
        h('button', { class: 'pn-x', type: 'button', 'aria-label': `Close ${p.title}`, title: `Close ${p.title}`, onclick: () => close(id) }, icon('x'))));
    }
    bar.append(h('span', { class: 'pn-bar-fill' }), addMenu(side, gi, g));
    const body = h('div', { class: 'pn-body' }, bodyOf(g.active));
    return h('section', { class: 'pn-group', dataset: { side, gi: String(gi) }, style: `flex-grow:${g.grow}` }, bar, body);
  }

  function addMenu(side, gi, g) {
    const closed = panes.filter((p) => !isOpen(p.id));
    const items = [
      ...closed.map((p) => [`Show ${p.title}`, () => openIn(p.id, side, gi), '', p.key ? { kbd: p.key } : {}]),
      closed.length ? '-' : null,
      side === 'bottom' ? [`Move ${known.get(g.active).title} to the right`, () => moveTo(g.active, 'right', layout.right.groups.length - 1)] : null,
      side === 'right' ? [`Move ${known.get(g.active).title} below the task`, () => moveTo(g.active, 'bottom', layout.bottom.groups.length - 1)] : null,
      g.tabs.length > 1 ? [`Put ${known.get(g.active).title} beside this group`, () => { layout[side].dir = 'row'; split(g.active, side, gi + 1); }] : null,
      g.tabs.length > 1 ? [`Put ${known.get(g.active).title} under this group`, () => { layout[side].dir = 'col'; split(g.active, side, gi + 1); }] : null,
      layout[side].groups.length > 1 ? [layout[side].dir === 'row' ? 'Stack these groups' : 'Put these groups side by side', () => { layout[side].dir = layout[side].dir === 'row' ? 'col' : 'row'; keep(); build(); }] : null,
      '-',
      ['Reset layout', () => reset()],
    ];
    return createMenu('Add or arrange panes', items, { iconOnly: true, icon: 'plus', title: 'Show a pane, move it, or reset the layout', align: 'end' });
  }

  // --- changes ---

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
    if (!w.g.tabs.length) layout[w.side].groups.splice(w.gi, 1);
    else if (w.g.active === id) w.g.active = w.g.tabs[0];
  }
  function close(id) {
    const w = where(id);
    const last = w && w.g.tabs.length === 1;
    const node = last ? (layout[w.side].groups.length === 1 ? root.querySelector(`.pn-dock.pn-${w.side}`) : root.querySelector(`.pn-group[data-side="${w.side}"][data-gi="${w.gi}"]`)) : null;
    const done = () => { take(id); keep(); build(); };
    if (!node || calm()) return done();
    node.classList.add('pn-leave');
    let ended = false;
    const end = () => { if (!ended) { ended = true; done(); } };
    node.addEventListener('animationend', end, { once: true });
    setTimeout(end, 260);           // in case the animation never runs
  }
  function openIn(id, side, gi, index = null) {
    take(id);
    const groups = layout[side].groups;
    if (!groups.length) groups.push({ tabs: [], active: id, grow: 1 });
    const g = groups[Math.min(Math.max(0, gi), groups.length - 1)];
    g.tabs.splice(index == null ? g.tabs.length : Math.min(index, g.tabs.length), 0, id);
    g.active = id;
    keep(); build();
  }
  function moveTo(id, side, gi) { openIn(id, side, gi < 0 ? 0 : gi); }
  function split(id, side, at) {
    take(id);
    const groups = layout[side].groups;
    groups.splice(Math.min(Math.max(0, at), groups.length), 0, { tabs: [id], active: id, grow: 1 });
    keep(); build();
  }
  function reset() { layout = clone(defaults); keep(); build(); }

  /** Show a pane (open it where it was or in the first group on the right) and optionally focus it. */
  function reveal(id, { focus = true } = {}) {
    if (!isOpen(id)) {
      const side = layout.right.groups.length || !layout.bottom.groups.length ? 'right' : 'bottom';
      openIn(id, side, 0);
    } else activate(id);
    if (focus) requestAnimationFrame(() => bodyOf(id).focus({ preventScroll: true }));
  }

  // --- tab keys: arrows move, Home/End jump, Delete closes ---

  function tabKeys(ev, side, gi, id) {
    const g = layout[side].groups[gi];
    const i = g.tabs.indexOf(id);
    let to = null;
    if (ev.key === 'ArrowRight') to = g.tabs[(i + 1) % g.tabs.length];
    else if (ev.key === 'ArrowLeft') to = g.tabs[(i - 1 + g.tabs.length) % g.tabs.length];
    else if (ev.key === 'Home') to = g.tabs[0];
    else if (ev.key === 'End') to = g.tabs[g.tabs.length - 1];
    else if (ev.key === 'Delete') { ev.preventDefault(); close(id); return; }
    if (!to) return;
    ev.preventDefault();
    activate(to, true);
  }

  // --- dragging a tab ---

  function pressTab(ev, id) {
    if (ev.button !== 0) return;
    const x0 = ev.clientX, y0 = ev.clientY;
    drag = { id, moved: false, ghost: null, hint: null, target: null };
    const move = (m) => {
      if (!drag.moved && Math.hypot(m.clientX - x0, m.clientY - y0) < DRAG_START) return;
      if (!drag.moved) begin();
      const z = zoomOf();
      drag.ghost.style.transform = `translate(${(m.clientX + 12) / z}px, ${(m.clientY + 10) / z}px)`;
      aim(m.clientX, m.clientY);
    };
    const up = () => {
      removeEventListener('pointermove', move); removeEventListener('pointerup', up); removeEventListener('keydown', esc, true);
      if (drag.moved) { finish(); setTimeout(() => { drag = null; }, 0); } else drag = null;
    };
    const esc = (k) => { if (k.key === 'Escape') { k.preventDefault(); k.stopPropagation(); drag.target = null; up(); } };
    addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('keydown', esc, true);
  }
  function begin() {
    drag.moved = true;
    drag.ghost = h('div', { class: 'pn-ghost', 'aria-hidden': 'true' }, known.get(drag.id).title);
    drag.hint = h('div', { class: 'pn-hint', 'aria-hidden': 'true', hidden: true });
    document.body.append(drag.ghost, drag.hint);
    document.documentElement.classList.add('pn-dragging');
  }
  function aim(x, y) {
    const at = document.elementFromPoint(x, y);
    let t = null, rect = null;
    const bar = at?.closest?.('.pn-bar');
    const grp = at?.closest?.('.pn-group');
    const mainEl = at?.closest?.('.pn-main');
    if (bar && grp) {
      const side = grp.dataset.side, gi = +grp.dataset.gi;
      const tabs = [...bar.querySelectorAll('.pn-tab')];
      let index = tabs.length;
      for (let i = 0; i < tabs.length; i++) { const r = tabs[i].getBoundingClientRect(); if (x < r.left + r.width / 2) { index = i; break; } }
      const ref = tabs[index]?.getBoundingClientRect() || tabs[tabs.length - 1]?.getBoundingClientRect() || bar.getBoundingClientRect();
      const lx = tabs[index] ? ref.left : ref.right;
      t = { kind: 'into', side, gi, index };
      rect = { left: lx - 2, top: ref.top + 4, width: 3, height: ref.height - 8 };
    } else if (grp) {
      const side = grp.dataset.side, gi = +grp.dataset.gi;
      const r = grp.getBoundingClientRect();
      const fx = (x - r.left) / r.width, fy = (y - r.top) / r.height;
      // Four zones over the group, shown while dragging: left or right puts the tab beside this group
      // (side by side, like editor groups), bottom stacks it under, the centre joins the group.
      const zone = fy > 0.7 && fy - 0.7 >= Math.max(0.3 - fx, fx - 0.7) ? 'bottom' : fx < 0.3 ? 'left' : fx > 0.7 ? 'right' : 'centre';
      if (zone === 'right') { t = { kind: 'split', side, at: gi + 1, dir: 'row' }; rect = { left: r.left + r.width / 2, top: r.top, width: r.width / 2, height: r.height }; }
      else if (zone === 'left') { t = { kind: 'split', side, at: gi, dir: 'row' }; rect = { left: r.left, top: r.top, width: r.width / 2, height: r.height }; }
      else if (zone === 'bottom') { t = { kind: 'split', side, at: gi + 1, dir: 'col' }; rect = { left: r.left, top: r.top + r.height / 2, width: r.width, height: r.height / 2 }; }
      else { t = { kind: 'into', side, gi, index: null }; rect = r; }
      showZones(r, zone);
    } else if (mainEl) {
      const r = mainEl.getBoundingClientRect();
      const fx = (x - r.left) / r.width, fy = (y - r.top) / r.height;
      if (fx > 0.6 && fx - 0.6 >= (fy - 0.6)) { t = { kind: 'split', side: 'right', at: layout.right.groups.length }; rect = { left: r.left + r.width * 0.6, top: r.top, width: r.width * 0.4, height: r.height }; }
      else if (fy > 0.6) { t = { kind: 'split', side: 'bottom', at: layout.bottom.groups.length }; rect = { left: r.left, top: r.top + r.height * 0.6, width: r.width, height: r.height * 0.4 }; }
    }
    if (!(grp && !bar)) showZones(null);
    drag.target = t;
    drag.hint.hidden = !rect;
    const z = zoomOf();
    if (rect) Object.assign(drag.hint.style, { left: `${rect.left / z}px`, top: `${rect.top / z}px`, width: `${rect.width / z}px`, height: `${rect.height / z}px` });
  }
  function finish() {
    const t = drag.target, id = drag.id;
    drag.ghost?.remove(); drag.hint?.remove(); showZones(null);
    document.documentElement.classList.remove('pn-dragging');
    if (!t) return;
    if (t.kind === 'split') {
      if (t.dir) layout[t.side].dir = t.dir;
      // Side by side on the right needs room for two: widen the dock if it was narrow.
      if (t.side === 'right' && t.dir === 'row') layout.right.size = Math.max(layout.right.size, 560);
      return split(id, t.side, t.at);
    }
    // Moving within the same group: the index counts the tab itself, so step past it.
    const w = where(id);
    let index = t.index;
    const target = layout[t.side].groups[t.gi];
    if (w && target === w.g && index != null && w.g.tabs.indexOf(id) < index) index--;
    const targetRef = target;
    take(id);
    const gi = layout[t.side].groups.indexOf(targetRef);
    if (gi < 0) { split(id, t.side, t.gi); return; }
    openIn(id, t.side, gi, index);
  }

  // The zone guide over a group while a tab is dragged: Left, Right, Below, Join.
  let zones = null;
  function showZones(r, active) {
    if (!r) { zones?.remove(); zones = null; return; }
    if (!zones) {
      zones = h('div', { class: 'pn-zones', 'aria-hidden': 'true' },
        ['left', 'right', 'bottom', 'centre'].map((z) => h('span', { class: `pn-zone z-${z}`, dataset: { z } }, { left: 'Left', right: 'Right', bottom: 'Below', centre: 'Join' }[z])));
      document.body.append(zones);
    }
    const z = zoomOf();
    Object.assign(zones.style, { left: `${r.left / z}px`, top: `${r.top / z}px`, width: `${r.width / z}px`, height: `${r.height / z}px` });
    zones.querySelectorAll('.pn-zone').forEach((e) => e.classList.toggle('on', e.dataset.z === active));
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
    s.addEventListener('dblclick', () => { apply(defaults[side].size); keep(); });
    s.addEventListener('keydown', (ev) => {
      const step = ev.shiftKey ? 64 : 16;
      const grow = side === 'right' ? { ArrowLeft: step, ArrowRight: -step } : { ArrowUp: step, ArrowDown: -step };
      if (!(ev.key in grow)) return;
      ev.preventDefault(); apply(layout[side].size + grow[ev.key]); keep();
    });
    return s;
  }

  function groupSplitter(side, gi) {
    const row = layout[side].dir === 'row';
    const s = h('div', { class: `pn-gsplit pn-gsplit-${row ? 'row' : 'col'}`, role: 'separator', tabindex: '0', 'aria-orientation': row ? 'vertical' : 'horizontal', 'aria-label': 'Resize these two groups' });
    s.addEventListener('pointerdown', (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault(); s.setPointerCapture(ev.pointerId);
      const a = s.previousElementSibling, b = s.nextElementSibling;
      const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
      const along = row ? 'width' : 'height', pos = row ? 'clientX' : 'clientY';
      const total = ra[along] + rb[along], start = ev[pos], ga = layout[side].groups[gi - 1], gb = layout[side].groups[gi], sum = ga.grow + gb.grow;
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
      const ga = layout[side].groups[gi - 1], gb = layout[side].groups[gi], d = 0.1 * dir * (ga.grow + gb.grow);
      if (ga.grow + d < 0.2 || gb.grow - d < 0.2) return;
      ga.grow += d; gb.grow -= d; keep(); build();
    });
    return s;
  }

  build();
  return {
    root, reveal, isOpen, reset, close,
    shown: shownIds,
    /** Draw the shown panes again (all, or the one id). */
    refresh(id) { for (const x of shownIds()) if (!id || x === id) render(x, bodyOf(x)); },
    rebuild: build,
    body: bodyOf,
  };
}
