// The sidebar (docs/designs/app-looks.md): the wordmark and search at the top, New task and
// Scheduled, then the tasks. "Now" leads, two lines each: what is going, what waits for the person
// and what stopped today, with what it wants in words; finished tasks follow on one line. Plugins
// and Settings are in the footer. Ctrl+B hides it. Back and Forward (Alt+Left and Alt+Right),
// Harness (Ctrl+Shift+H) and Help (?) stay on their keys and in Ctrl+K.
import { h, clear, iconButton, shortDate, STATUS, isLive } from '../dom.js';
import { icon, logo } from '../icons.js';
import { state, set, on, base } from '../store.js';
import { openNewTask, openSettings, refreshSessions, togglePinnedSession, togglePanel, openTask } from '../app.js';
import { errorBox, armedButton, removeRun, kindOf, taskName } from './run.js';
import { openPalette } from './palette.js';
import { zoomOf } from '../ui/pop.js';
import { mark, markOf } from '../ui/mark.js';
import { arrange, line2, wsKey } from '../ui/tasklist.js';
import { keep, sameInside } from '../ui/keep.js';
import { appear } from '../ui/motion.js';
import { askTitle, summarize } from '../summary.js';
import { get } from '../api.js';
import { openScheduled } from './scheduled.js';

let el = {};

/** A key chip: "Ctrl K". */
export const kbd = (text) => h('span', { class: 'fkbd', 'aria-hidden': 'true' }, text);

export function mountNav(column, barStart) {
  el.list = h('nav', { class: 'sb-list', 'aria-label': 'Tasks' });
  el.list.addEventListener('keydown', listKeys);
  el.newTask = h('button', { class: 'sb-new', type: 'button', onclick: () => openNewTask(), title: 'New task (Ctrl+N)', 'aria-keyshortcuts': 'Control+N' },
    icon('plus'), h('span', null, 'New task'), kbd('Ctrl N'));
  const foot = (ic, label, fn, title) => h('button', { class: 'sb-foot-row', type: 'button', onclick: fn, title: title || label }, icon(ic), h('span', null, label));
  el.settings = foot('sliders', 'Settings', () => openSettings(), 'Settings (Ctrl+,)');
  // Scheduled sits right under New task: starting work and setting work to start are neighbours.
  el.sched = foot('clock', 'Scheduled', () => openScheduled(), 'Tasks that run on a schedule');
  el.sched.classList.add('sb-sched');
  el.schedCount = h('span', { class: 'sb-count', 'aria-hidden': 'true' });
  el.sched.append(el.schedCount);
  clear(column,
    h('div', { class: 'sb-top pywebview-drag-region', 'data-tauri-drag-region': '' },
      h('span', { class: 'sb-word', 'data-tauri-drag-region': '' }, logo(), h('span', null, 'cuse')),
      h('button', { class: 'sb-search', type: 'button', onclick: () => openPalette(), title: 'Search tasks, workspaces and commands (Ctrl+K)', 'aria-label': 'Search', 'aria-keyshortcuts': 'Control+K' },
        icon('search'), kbd('Ctrl K'))),
    el.newTask,
    el.sched,
    el.list,
    h('div', { class: 'sb-foot' },
      foot('grid4', 'Plugins', () => openSettings('plugins')),
      el.settings));
  // The sidebar resizes from its right edge; the width is kept on this device.
  const saved = (() => { try { return parseInt(localStorage.getItem('cuse.leftW'), 10); } catch { return 0; } })();
  if (saved >= 200 && saved <= 520) document.documentElement.style.setProperty('--left-w', `${saved}px`);
  const grip = h('div', { class: 'tcol-resize', role: 'separator', 'aria-orientation': 'vertical', 'aria-label': 'Resize the sidebar', tabindex: '0', title: 'Drag to resize; double-click to reset' });
  const setW = (w) => { w = Math.round(Math.min(520, Math.max(200, w))); document.documentElement.style.setProperty('--left-w', `${w}px`); try { localStorage.setItem('cuse.leftW', String(w)); } catch { /* kept for this session only */ } };
  grip.addEventListener('pointerdown', (ev) => {
    if (ev.button !== 0) return;
    ev.preventDefault(); grip.setPointerCapture(ev.pointerId);
    const x0 = ev.clientX, w0 = column.getBoundingClientRect().width;
    document.documentElement.classList.add('pn-resizing');
    const mv = (m) => setW(w0 + (m.clientX - x0) / zoomOf());
    const up = () => { grip.removeEventListener('pointermove', mv); document.documentElement.classList.remove('pn-resizing'); };
    grip.addEventListener('pointermove', mv);
    grip.addEventListener('pointerup', up, { once: true }); grip.addEventListener('pointercancel', up, { once: true });
  });
  grip.addEventListener('dblclick', () => { document.documentElement.style.removeProperty('--left-w'); try { localStorage.removeItem('cuse.leftW'); } catch { /* nothing kept */ } });
  grip.addEventListener('keydown', (ev) => { const d = { ArrowLeft: -16, ArrowRight: 16 }[ev.key]; if (d) { ev.preventDefault(); setW(column.getBoundingClientRect().width + d); } });
  column.append(grip);
  // With the sidebar hidden (Ctrl+B), the bar's left end brings it back.
  el.show = h('button', { class: 'fbar-btn', type: 'button', 'aria-label': 'Show the sidebar', title: 'Show the sidebar (Ctrl+B)', 'aria-keyshortcuts': 'Control+B', onclick: () => togglePanel('left') }, icon('panelLeft'));
  clear(barStart, el.show);
  on(['workspaces'], schedule);
  on(['sessions', 'sessionsStatus', 'current', 'view', 'pinnedSessions', 'pending', 'events', 'runstatus'], schedule);
  on(['view', 'current', 'panels'], renderPlace);
  on(['schedules'], () => { el.schedCount.textContent = state.schedules.length ? String(state.schedules.length) : ''; });
  renderPlace();
  loadWorkspaces();
}

// Where you are: New task is selected on the empty page; Settings while it is open.
function renderPlace() {
  const p = base();
  const home = p === 'run' && !state.current;
  el.newTask.classList.toggle('on', home);
  el.newTask.setAttribute('aria-current', home ? 'page' : 'false');
  el.settings.classList.toggle('on', state.view === 'settings');
  el.sched.classList.toggle('on', base() === 'scheduled');
  el.sched.setAttribute('aria-current', base() === 'scheduled' ? 'page' : 'false');
  el.show.hidden = !!state.panels.left;
}

let queued = false;
function schedule() { if (queued) return; queued = true; requestAnimationFrame(() => { queued = false; render(); }); }

function render() {
  const { sessions, sessionsStatus } = state;
  if (sessionsStatus === 'loading' && !sessions.length) return clear(el.list, listSkeleton());
  if (sessionsStatus === 'error' && !sessions.length) return clear(el.list, errorBox(`Tasks could not be loaded. ${state.sessionsError}`, refreshSessions));
  if (!sessions.length) return clear(el.list, h('p', { class: 'sb-empty' }, 'Your tasks appear here, grouped by workspace.'));
  if (el.list.firstChild && !el.list.firstChild.dataset?.key) clear(el.list);        // the skeleton, or a message
  const first = !el.list.firstChild;
  const groups = arrange(sessions, { kindOf, pinned: state.pinnedSessions || [], spaces: state.workspaces || [] });
  keep(el.list, groups.map(section), first ? {} : { enter: appear });
}

const listSkeleton = () => h('div', { class: 'sk-list', 'aria-busy': 'true', 'aria-label': 'Loading' }, [70, 82, 60, 76, 64].map((w) => h('span', null, h('i', { class: 'sk-line', style: `width:${w}%` }), h('i', { class: 'sk-line sm', style: `width:${w - 24}%` }))));

function section(g) {
  const box = h('section', { class: `sb-group${g.now ? ' now' : ''}`, 'aria-label': g.name, dataset: { key: `g:${g.name}` } },
    h('h3', { class: 'sb-ws' }, g.name), h('div', { class: 'sb-rows' }, g.rows.map((s) => row(s, g.now))));
  box._update = (n) => keep(box.lastChild, [...n.lastChild.children], { enter: appear });
  return box;
}

/** What a task is on or wants, from what this page knows of its run. */
function aboutOf(s) {
  const r = state.runs.get(s.id), q = r?.pending?.[0];
  const step = r?.load === 'ready' ? r.events.filter((e) => e.type === 'tool' && e.name !== 'finish' && e.name !== 'update_plan').length : s.steps;
  return { step, ask: q?.kind, title: q?.kind === 'approval' ? askTitle(q.tool, summarize(q.tool, q.args, '')) : '', cut: s.cut_off };
}

function row(s, now) {
  const selected = s.id === state.current && base() === 'run';
  const pinned = (state.pinnedSessions || []).includes(s.id);
  const name = taskName(s.goal);
  const kind = kindOf(s), about = now ? aboutOf(s) : {};
  const m = now ? markOf(kind, s.status, about.ask) : '';
  const says = now ? line2(kind, s.status, about) : '';
  const actions = h('div', { class: 'sb-acts' },
    iconButton('pin', `${pinned ? 'Unpin' : 'Pin'} ${name}`, (ev) => { ev.stopPropagation(); togglePinnedSession(s.id); }, { class: `btn-icon${pinned ? ' on' : ''}`, 'aria-pressed': String(pinned) }),
    !isLive(s.status) ? armedButton('', 'Remove?', () => removeRun(s.id), { icon: 'trash', kind: 'icon-armed', 'aria-label': `Remove ${name}`, title: 'Remove (click twice)' }) : null);
  const word = STATUS[s.status] || s.status || '';
  const main = h('button', {
    class: 'sb-main', type: 'button', 'aria-current': selected ? 'page' : null,
    onclick: () => openTask(s.id),
    title: `${s.goal}\n${word}, ${shortDate(s.started)}`,
  },
  m ? mark(m) : null,
  h('span', { class: 'sb-t' }, name),
  says ? h('span', { class: `sb-s k-${kind}` }, says) : h('span', { class: 'sr-only' }, `, ${word}`));
  const box = h('div', { class: `sb-row${now ? ' two' : ''}${selected ? ' on' : ''}`, dataset: { id: s.id, key: s.id } }, main, actions);
  // The row stays the element it is: only what it says changes, so hover and motion go on.
  box._update = (n) => {
    const [a, acts] = box.children, [b, acts2] = n.children;
    box.className = n.className; a.title = b.title;
    if (b.hasAttribute('aria-current')) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    if (!sameInside(a, b)) a.replaceChildren(...b.childNodes);
    if (!acts.isEqualNode(acts2)) acts.replaceWith(acts2);
  };
  return box;
}

export { wsKey };

export async function loadWorkspaces() {
  try { set({ workspaces: await get('/api/workspaces') }); } catch { /* the list still shows by folder */ }
}

function listKeys(ev) {
  if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
  const rows = [...el.list.querySelectorAll('.sb-main')];
  const i = rows.indexOf(document.activeElement);
  if (i < 0) return;
  ev.preventDefault();
  rows[i + (ev.key === 'ArrowDown' ? 1 : -1)]?.focus();
}
