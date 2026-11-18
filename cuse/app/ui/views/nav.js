// The left side (docs/designs/app-v3.md): an app rail (New task, Search, Harness, Settings,
// connection), then the task column: Needs you, Running, Pinned, then history by day. Each task
// is two lines: its goal, and what it is doing now or how it ended.
import { h, clear, iconButton, shortDate, dayGroup, STATUS, isLive } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on } from '../store.js';
import { openNewTask, openSettings, openHarness, refreshSessions, togglePinnedSession, togglePanel, openTask } from '../app.js';
import { skeleton, errorBox, previewOf, armedButton, removeRun, kindOf, kindGlyph } from './run.js';
import { openPalette } from './palette.js';
import { openHelp } from '../ui/shortcuts.js';

let el = {};

export function mountNav(rail, column) {
  const railBtn = (name, label, fn, extra = {}) => h('button', { class: 'rail-btn', type: 'button', 'aria-label': label, title: label, onclick: fn, ...extra }, icon(name), h('span', { class: 'rail-word', 'aria-hidden': 'true' }, extra.word || ''));
  el.conn = h('span', { class: 'rail-conn', role: 'status' });
  el.railNew = railBtn('plus', 'New task (Ctrl+N)', () => openNewTask(), { word: 'New', 'aria-keyshortcuts': 'Control+N', class: 'rail-btn rail-new' });
  el.railTasks = railBtn('tasks', 'Tasks: show or hide the task list (Ctrl+B)', () => {
    // From Settings or Harness, Tasks goes back to the tasks with the list open.
    if (state.view !== 'run') { set({ view: 'run', panels: { ...state.panels, left: true } }); return; }
    togglePanel('left');
  }, { word: 'Tasks', id: 'toggle-left', 'aria-pressed': 'true' });
  el.railHelp = railBtn('question', 'Help: where things are, and keyboard shortcuts (?)', () => openHelp(), { word: 'Help', 'aria-keyshortcuts': '?' });
  el.railHarness = railBtn('gauge', 'Harness workspace (Ctrl+Shift+H)', () => openHarness(), { word: 'Harness', id: 'open-harness', 'aria-keyshortcuts': 'Control+Shift+H' });
  el.railSettings = railBtn('settings', 'Settings (Ctrl+,)', () => openSettings(), { word: 'Settings' });
  clear(rail,
    el.railNew,
    railBtn('search', 'Search tasks and commands (Ctrl+K)', () => openPalette(), { word: 'Search', 'aria-keyshortcuts': 'Control+K' }),
    el.railTasks,
    h('span', { class: 'spacer' }),
    el.railHelp, el.railHarness, el.railSettings, el.conn);

  el.list = h('nav', { class: 'tlist', 'aria-label': 'Tasks' });
  el.list.addEventListener('keydown', listKeys);
  clear(column,
    h('div', { class: 'tcol-head' },
      h('h2', { class: 'tcol-title' }, 'Tasks'),
      h('button', { class: 'tcol-search', type: 'button', onclick: () => openPalette(), 'aria-keyshortcuts': 'Control+K Control+F' },
        icon('search'), h('span', null, 'Search tasks'), h('kbd', null, 'Ctrl K'))),
    el.list);
  on(['sessions', 'sessionsStatus', 'current', 'view', 'pinnedSessions', 'pending', 'events', 'runstatus'], schedule);
  on(['connection'], renderConn);
  on(['view', 'current', 'panels'], renderRail);
  renderConn(); renderRail();
}

let queued = false;
function schedule() { if (queued) return; queued = true; requestAnimationFrame(() => { queued = false; render(); }); }

function renderRail() {
  el.railNew.classList.toggle('on', state.view === 'run' && !state.current);
  el.railHarness.classList.toggle('on', state.view === 'harness');
  el.railSettings.classList.toggle('on', state.view === 'settings');
  const listShown = !!state.panels.left && state.view === 'run';
  el.railTasks.classList.toggle('on', state.view === 'run' && !!state.current);
  el.railTasks.setAttribute('aria-pressed', String(listShown));
}

function renderConn() {
  const [k, words] = state.connection === 'open' ? ['online', 'Connected'] : state.connection === 'lost' ? ['lost', 'Reconnecting'] : ['connecting', 'Connecting'];
  el.conn.className = `rail-conn ${k}`;
  el.conn.title = words;
  clear(el.conn, h('i', { 'aria-hidden': 'true' }), h('span', { class: 'sr-only' }, words));
}

function render() {
  const { sessions, sessionsStatus } = state;
  if (sessionsStatus === 'loading' && !sessions.length) return clear(el.list, skeleton(6));
  if (sessionsStatus === 'error' && !sessions.length) return clear(el.list, errorBox(`Tasks could not be loaded. ${state.sessionsError}`, refreshSessions));
  if (!sessions.length) return clear(el.list, h('p', { class: 'empty' }, 'No tasks yet. Start one with New task.'));
  const focusedId = document.activeElement?.closest?.('.trow')?.dataset.id;
  const pinned = new Set(state.pinnedSessions || []);
  const need = sessions.filter((s) => s.status === 'waiting');
  const live = sessions.filter((s) => s.status === 'running' || s.status === 'paused');
  const pins = sessions.filter((s) => pinned.has(s.id) && !isLive(s.status));
  const rest = sessions.filter((s) => !isLive(s.status) && !pinned.has(s.id));
  const days = new Map();
  for (const s of rest) { const g = dayGroup(s.started); if (!days.has(g)) days.set(g, []); days.get(g).push(s); }
  const group = (name, rows, cls = '') => rows.length ? h('section', { class: `tgroup ${cls}`, 'aria-label': name },
    h('h3', { class: 'tgroup-head' }, h('span', null, name), cls ? h('span', { class: 'tgroup-n' }, String(rows.length)) : null), rows.map(row)) : null;
  clear(el.list,
    group('Needs you', need, 'need'),
    group('Running', live, 'live'),
    group('Pinned', pins),
    [...days].map(([name, rows]) => group(name, rows)));
  if (focusedId) el.list.querySelector(`.trow[data-id="${CSS.escape(focusedId)}"] .trow-main`)?.focus();
}

function row(s) {
  const selected = s.id === state.current && state.view === 'run';
  const pinned = (state.pinnedSessions || []).includes(s.id);
  const kind = kindOf(s);
  const preview = previewOf(s);
  const actions = h('div', { class: 'trow-actions' },
    iconButton('pin', `${pinned ? 'Unpin' : 'Pin'} ${s.goal}`, (ev) => { ev.stopPropagation(); togglePinnedSession(s.id); }, { class: `btn-icon${pinned ? ' on' : ''}`, 'aria-pressed': String(pinned) }),
    !isLive(s.status) ? iconButton('play', `Run again: ${s.goal}`, (ev) => { ev.stopPropagation(); openNewTask(s.goal); }) : null,
    !isLive(s.status) ? armedButton('', 'Remove?', () => removeRun(s.id), { icon: 'trash', kind: 'icon-armed', 'aria-label': `Remove ${s.goal}`, title: 'Remove (click twice)' }) : null);
  return h('div', { class: `trow k-${kind}${selected ? ' selected' : ''}${pinned ? ' pinned' : ''}`, dataset: { id: s.id } },
    h('button', {
      class: 'trow-main', type: 'button', 'aria-current': selected ? 'page' : null,
      onclick: () => openTask(s.id),
      title: `${s.goal}\n${STATUS[s.status] || s.status || ''}, ${shortDate(s.started)}`,
    },
    h('span', { class: 'trow-mark', 'aria-hidden': 'true' }),
    h('span', { class: 'trow-goal' }, s.goal),
    h('span', { class: 'trow-time' }, shortDate(s.started)),
    h('span', { class: 'trow-preview' }, kindGlyph(kind), s.scheduled ? h('span', { class: 'sched', title: 'Scheduled run' }, icon('clock')) : null, h('span', { class: 'trow-preview-text' }, preview)),
    h('span', { class: 'sr-only' }, `, ${STATUS[s.status] || s.status}`)),
    actions);
}

function listKeys(ev) {
  if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
  const rows = [...el.list.querySelectorAll('.trow-main')];
  const i = rows.indexOf(document.activeElement);
  if (i < 0) return;
  ev.preventDefault();
  rows[i + (ev.key === 'ArrowDown' ? 1 : -1)]?.focus();
}
