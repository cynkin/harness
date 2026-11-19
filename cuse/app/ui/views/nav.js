// The way around (docs/designs/app-v3.md, "Less, and a new way around"). The title bar carries
// it, mouse first: Back and Forward; two places, Tasks and Harness, as a switch; search; the
// "needs you" jump; New task; Help; Settings (an overlay over wherever you are). The task column
// lives in the Tasks place only: Needs you, Running, Pinned, then history by day.
import { h, clear, iconButton, shortDate, dayGroup, STATUS, isLive } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, base } from '../store.js';
import { openNewTask, openSettings, openHarness, refreshSessions, togglePinnedSession, togglePanel, openTask, openTasks, closeSettings, goHistory, canGo, needsYou, nextNeedsYou } from '../app.js';
import { skeleton, errorBox, previewOf, armedButton, removeRun, kindOf, kindGlyph } from './run.js';
import { openPalette } from './palette.js';
import { openHelp } from '../ui/shortcuts.js';

let el = {};

export function mountNav(places, end, column) {
  const tb = (name, label, fn, extra = {}) => h('button', { class: 'tb-btn', type: 'button', 'aria-label': label.replace(/\s*\([^)]*\)$/, ''), title: label, onclick: fn, ...extra }, icon(name));
  el.back = tb('arrowLeft', 'Back (Alt+Left)', () => goHistory(-1), { 'aria-keyshortcuts': 'Alt+ArrowLeft' });
  el.fwd = tb('arrowRight', 'Forward (Alt+Right)', () => goHistory(1), { 'aria-keyshortcuts': 'Alt+ArrowRight' });
  el.list = null;
  el.toggle = tb('panelLeft', 'Show or hide the task list (Ctrl+B)', () => togglePanel('left'), { class: 'tb-btn tb-toggle', 'aria-keyshortcuts': 'Control+B' });
  const place = (key, label, ic, fn, extra = {}) => h('button', { class: 'place', type: 'button', dataset: { place: key }, onclick: fn, ...extra }, icon(ic), h('span', null, label));
  el.tasks = place('run', 'Tasks', 'tasks', () => openTasks());
  el.harness = place('harness', 'Harness', 'gauge', () => openHarness(), { title: 'Harness: runs, bench results and traces (Ctrl+Shift+H)', 'aria-keyshortcuts': 'Control+Shift+H' });
  clear(places, h('span', { class: 'tb-arrows' }, el.back, el.fwd),
    h('div', { class: 'switch', role: 'group', 'aria-label': 'Places' }, el.tasks, el.harness), el.toggle);

  el.need = h('button', { class: 'need-jump', type: 'button', onclick: nextNeedsYou, 'aria-keyshortcuts': 'Control+J', title: 'Go to the next task that needs you (Ctrl+J)', hidden: true });
  el.conn = h('span', { class: 'tb-conn', role: 'status' });
  clear(end,
    h('button', { class: 'tb-search', type: 'button', onclick: () => openPalette(), 'aria-keyshortcuts': 'Control+K', title: 'Search tasks and commands (Ctrl+K)' },
      icon('search'), h('span', null, 'Search'), h('kbd', null, 'Ctrl K')),
    el.need,
    h('button', { class: 'btn primary tb-new', type: 'button', onclick: () => openNewTask(), 'aria-keyshortcuts': 'Control+N', title: 'New task (Ctrl+N)' }, icon('plus'), h('span', null, 'New task')),
    tb('question', 'Help: where things are, and keyboard shortcuts (?)', () => openHelp(), { 'aria-keyshortcuts': '?' }),
    el.settings = tb('settings', 'Settings (Ctrl+,)', () => (state.view === 'settings' ? closeSettings() : openSettings()), { 'aria-keyshortcuts': 'Control+,' }),
    el.conn);

  el.list = h('nav', { class: 'tlist', 'aria-label': 'Tasks' });
  el.list.addEventListener('keydown', listKeys);
  clear(column, el.list);
  on(['sessions', 'sessionsStatus', 'current', 'view', 'pinnedSessions', 'pending', 'events', 'runstatus'], schedule);
  on(['connection'], renderConn);
  on(['view', 'current', 'panels', 'history', 'sessions', 'runstatus'], renderBar);
  renderConn(); renderBar();
}

// The bar says where you are: the place is pressed; the arrows are live only when they lead somewhere.
function renderBar() {
  const p = base();
  el.tasks.classList.toggle('on', p === 'run'); el.tasks.setAttribute('aria-current', p === 'run' ? 'page' : 'false');
  el.harness.classList.toggle('on', p === 'harness'); el.harness.setAttribute('aria-current', p === 'harness' ? 'page' : 'false');
  el.tasks.title = p === 'run' ? 'Tasks' : 'Back to your tasks';
  el.toggle.hidden = p !== 'run';
  el.toggle.setAttribute('aria-pressed', String(!!state.panels.left));
  el.back.disabled = !canGo(-1); el.fwd.disabled = !canGo(1);
  el.settings.classList.toggle('on', state.view === 'settings'); el.settings.setAttribute('aria-pressed', String(state.view === 'settings'));
  // Others waiting on the person: always in sight, one click away. It only moves; it never answers.
  const others = needsYou().filter((x) => !(x.id === state.current && p === 'run'));
  el.need.hidden = !others.length;
  if (others.length) clear(el.need, h('span', { class: 'need-mark', 'aria-hidden': 'true' }), h('span', null, others.length === 1 ? '1 needs you' : `${others.length} need you`));
}

function renderConn() {
  const [k, words] = state.connection === 'open' ? ['online', 'Connected to the app\'s server'] : state.connection === 'lost' ? ['lost', 'Reconnecting'] : ['connecting', 'Connecting'];
  el.conn.className = `tb-conn ${k}`;
  el.conn.title = words;
  clear(el.conn, h('i', { 'aria-hidden': 'true' }), h('span', { class: 'sr-only' }, words));
}

let queued = false;
function schedule() { if (queued) return; queued = true; requestAnimationFrame(() => { queued = false; render(); }); }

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
  const selected = s.id === state.current && base() === 'run';
  const pinned = (state.pinnedSessions || []).includes(s.id);
  const kind = kindOf(s);
  const preview = previewOf(s);
  const actions = h('div', { class: 'trow-actions' },
    iconButton('pin', `${pinned ? 'Unpin' : 'Pin'} ${s.goal}`, (ev) => { ev.stopPropagation(); togglePinnedSession(s.id); }, { class: `btn-icon${pinned ? ' on' : ''}`, 'aria-pressed': String(pinned) }),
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
