// The sidebar (docs/designs/app-v4.md, section 2): the wordmark and search at the top, New task,
// the tasks grouped by workspace (one line each: a status dot, the name, the date), and Plugins,
// Scheduled, Settings and the profile in the footer. 260 px, Ctrl+B hides it. Back and Forward
// (Alt+Left and Alt+Right), Harness (Ctrl+Shift+H) and Help (?) stay on their keys and in Ctrl+K.
import { h, clear, iconButton, shortDate, STATUS, isLive } from '../dom.js';
import { icon, logo } from '../icons.js';
import { state, set, on, base } from '../store.js';
import { openNewTask, openSettings, refreshSessions, togglePinnedSession, togglePanel, openTask } from '../app.js';
import { skeleton, errorBox, armedButton, removeRun, kindOf, taskName } from './run.js';
import { openPalette } from './palette.js';
import { sheet } from './sheets.js';
import { zoomOf } from '../ui/pop.js';
import { get } from '../api.js';

let el = {};

/** A key chip: "Ctrl K". */
export const kbd = (text) => h('span', { class: 'fkbd', 'aria-hidden': 'true' }, text);

/** The status dot a task shows (app-v4.md, section 2): white breathing while it runs, amber when
 * it needs the person, grey while paused, red when it stopped or failed, none when it is done. */
export function dotKind(s) {
  const k = kindOf(s);
  return k === 'work' ? 'run' : k === 'need' ? 'needs' : k === 'paused' ? 'paused' : k === 'stop' ? 'bad' : 'none';
}

export function mountNav(column, barStart) {
  el.list = h('nav', { class: 'sb-list', 'aria-label': 'Tasks' });
  el.list.addEventListener('keydown', listKeys);
  el.newTask = h('button', { class: 'sb-new', type: 'button', onclick: () => openNewTask(), title: 'New task (Ctrl+N)', 'aria-keyshortcuts': 'Control+N' },
    icon('plus'), h('span', null, 'New task'), kbd('Ctrl N'));
  const foot = (ic, label, fn, title) => h('button', { class: 'sb-foot-row', type: 'button', onclick: fn, title: title || label }, icon(ic), h('span', null, label));
  el.settings = foot('sliders', 'Settings', () => openSettings(), 'Settings (Ctrl+,)');
  el.me = h('button', { class: 'sb-foot-row sb-me', type: 'button', title: 'Your profile and this PC (Settings › About)', onclick: () => openSettings('about') });
  clear(column,
    h('div', { class: 'sb-top pywebview-drag-region', 'data-tauri-drag-region': '' },
      h('span', { class: 'sb-word', 'data-tauri-drag-region': '' }, logo(), h('span', null, 'cuse')),
      h('button', { class: 'sb-search', type: 'button', onclick: () => openPalette(), title: 'Search tasks, workspaces and commands (Ctrl+K)', 'aria-label': 'Search', 'aria-keyshortcuts': 'Control+K' },
        icon('search'), kbd('Ctrl K'))),
    el.newTask,
    el.list,
    h('div', { class: 'sb-foot' },
      foot('grid4', 'Plugins', () => openSettings('plugins')),
      foot('clock', 'Scheduled', () => openScheduled(), 'Tasks that run on a schedule'),
      el.settings,
      el.me));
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
  const drawMe = () => {
    const name = state.info?.user || 'You';
    const initials = name.split(/[\s._-]+/).filter(Boolean).slice(0, 1).map((x) => x[0].toUpperCase()).join('') || 'Y';
    clear(el.me, h('span', { class: 'sb-avatar', 'aria-hidden': 'true' }, initials), h('span', { class: 'sb-me-name' }, name));
  };
  on(['info'], drawMe); drawMe();
  on(['workspaces'], schedule);
  on(['sessions', 'sessionsStatus', 'current', 'view', 'pinnedSessions', 'pending', 'events', 'runstatus'], schedule);
  on(['view', 'current', 'panels'], renderPlace);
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
  el.show.hidden = !!state.panels.left;
}

let queued = false;
function schedule() { if (queued) return; queued = true; requestAnimationFrame(() => { queued = false; render(); }); }

function render() {
  const { sessions, sessionsStatus } = state;
  if (sessionsStatus === 'loading' && !sessions.length) return clear(el.list, skeleton(6));
  if (sessionsStatus === 'error' && !sessions.length) return clear(el.list, errorBox(`Tasks could not be loaded. ${state.sessionsError}`, refreshSessions));
  if (!sessions.length) return clear(el.list, h('p', { class: 'sb-empty' }, 'Your tasks appear here, grouped by workspace.'));
  const focusedId = document.activeElement?.closest?.('.sb-row')?.dataset.id;
  const pinned = new Set(state.pinnedSessions || []);
  // By workspace (its folder), newest first inside; a task from no kept workspace goes under its
  // folder's own name. Pinned tasks lead, in a group of their own.
  const spaces = new Map((state.workspaces || []).map((w) => [wsKey(w.folder), { name: w.name, rows: [] }]));
  const pins = [];
  for (const s of sessions) {
    if (pinned.has(s.id)) { pins.push(s); continue; }
    const k = wsKey(s.workdir || '');
    if (!spaces.has(k)) spaces.set(k, { name: s.workdir ? s.workdir.split(/[\\/]/).filter(Boolean).pop() : 'No workspace', rows: [] });
    spaces.get(k).rows.push(s);
  }
  const group = (name, rows) => (rows.length ? h('section', { class: 'sb-group', 'aria-label': name }, h('h3', { class: 'sb-ws' }, name), rows.map(row)) : null);
  clear(el.list, group('Pinned', pins), [...spaces.values()].map((w) => group(w.name, w.rows)));
  if (focusedId) el.list.querySelector(`.sb-row[data-id="${CSS.escape(focusedId)}"] .sb-main`)?.focus();
}

function row(s) {
  const selected = s.id === state.current && base() === 'run';
  const pinned = (state.pinnedSessions || []).includes(s.id);
  const name = taskName(s.goal);
  const actions = h('div', { class: 'sb-acts' },
    iconButton('pin', `${pinned ? 'Unpin' : 'Pin'} ${name}`, (ev) => { ev.stopPropagation(); togglePinnedSession(s.id); }, { class: `btn-icon${pinned ? ' on' : ''}`, 'aria-pressed': String(pinned) }),
    !isLive(s.status) ? armedButton('', 'Remove?', () => removeRun(s.id), { icon: 'trash', kind: 'icon-armed', 'aria-label': `Remove ${name}`, title: 'Remove (click twice)' }) : null);
  const word = STATUS[s.status] || s.status || '';
  return h('div', { class: `sb-row${selected ? ' on' : ''}`, dataset: { id: s.id } },
    h('button', {
      class: 'sb-main', type: 'button', 'aria-current': selected ? 'page' : null,
      onclick: () => openTask(s.id),
      title: `${s.goal}\n${word}, ${shortDate(s.started)}`,
    },
    h('span', { class: `fdot ${dotKind(s)}`, 'aria-hidden': 'true' }),
    h('span', { class: 'sb-t' }, name),
    h('span', { class: 'sb-d' }, shortDate(s.started)),
    h('span', { class: 'sr-only' }, `, ${word}`)),
    actions);
}

/** Scheduled: the schedules in <home>/schedules.toml, read-only; made with `cuse schedule add`. */
export async function openScheduled() {
  const body = h('div', { class: 'sched-list' }, skeleton(3));
  sheet({ label: 'Scheduled', cls: 'sched-sheet', body: h('div', null, h('h2', { class: 'sheet-title' }, 'Scheduled'), body) });
  let rows;
  try { rows = await get('/api/schedules'); } catch (e) { clear(body, errorBox(`Schedules could not be loaded. ${e.message}`)); return; }
  if (!rows.length) { clear(body, h('p', { class: 'empty' }, 'Nothing is scheduled. Add one in a terminal: ', h('code', null, 'cuse schedule add'), '.')); return; }
  clear(body, rows.map((s) => h('div', { class: 'sched-row' },
    h('span', { class: 'sched-icon', 'aria-hidden': 'true' }, icon('clock')),
    h('div', { class: 'sched-main' }, h('div', { class: 'sched-goal' }, s.goal || s.id),
      h('div', { class: 'small muted' }, [`every ${s.every || 'day'}`, s.at ? `at ${s.at}` : '', s.workdir ? `in ${String(s.workdir).split(/[\\/]/).filter(Boolean).pop()}` : '', s.mode || ''].filter(Boolean).join(' · '))),
    h('span', { class: `chip-state ${s.installed ? 'st-on' : 'st-off'}` }, s.installed ? 'On' : 'Not installed'))));
}

/** A folder as one comparable text: slashes one way, no trailing one, case folded (Windows). */
export const wsKey = (f) => String(f || '').replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();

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
