// The way around (docs/designs/app-v3.md, "Less, and a new way around"). The title bar carries
// it, mouse first: Back and Forward; two places, Tasks and Harness, as a switch; search; the
// "needs you" jump; New task; Help; Settings (an overlay over wherever you are). The task column
// lives in the Tasks place only: Needs you, Running, Pinned, then history by day.
import { h, clear, iconButton, shortDate, dayGroup, STATUS, isLive } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, base } from '../store.js';
import { openNewTask, openSettings, openHarness, refreshSessions, togglePinnedSession, togglePanel, openTask, openTasks, closeSettings, goHistory, canGo, needsYou, nextNeedsYou } from '../app.js';
import { skeleton, errorBox, previewOf, armedButton, removeRun, kindOf, kindGlyph } from './run.js';
import { openNewWorkspace } from './home.js';
import { openPalette } from './palette.js';
import { sheet } from './sheets.js';
import { zoomOf } from '../ui/pop.js';
import { get } from '../api.js';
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
  // Left: where you are and how to move (arrows, places, the list), then Settings and Help.
  el.settings = tb('settings', 'Settings (Ctrl+,)', () => (state.view === 'settings' ? closeSettings() : openSettings()), { 'aria-keyshortcuts': 'Control+,' });
  clear(places, h('span', { class: 'tb-group' }, el.back, el.fwd),
    h('div', { class: 'switch', role: 'group', 'aria-label': 'Places' }, el.tasks, el.harness),
    h('span', { class: 'tb-group' }, el.toggle, tb('question', 'Help: where things are, and keyboard shortcuts (?)', () => openHelp(), { 'aria-keyshortcuts': '?' })));

  el.need = h('button', { class: 'need-jump', type: 'button', onclick: nextNeedsYou, 'aria-keyshortcuts': 'Control+J', title: 'Go to the next task that needs you (Ctrl+J)', hidden: true });
  clear(end, el.need);

  el.list = h('nav', { class: 'tlist', 'aria-label': 'Tasks' });
  el.list.addEventListener('keydown', listKeys);
  // Search: chats and workspaces, results grouped by workspace. Ctrl+K still opens the palette.
  el.wsFilter = h('input', { class: 'ws-filter', type: 'search', placeholder: 'Search', 'aria-label': 'Search chats and workspaces', spellcheck: 'false' });
  el.wsFilter.addEventListener('input', schedule);
  el.wsFilter.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && el.wsFilter.value) { ev.stopPropagation(); el.wsFilter.value = ''; schedule(); } });
  loadWorkspaces();
  // The top of the task list: <icon> <name> rows, each leading somewhere no other button on the
  // page does: New (task), Search (tasks, workspaces, commands), Plugins, Scheduled. Harness is
  // only in the title bar.
  const link = (ic, label, fn, title, extra = {}) => h('button', { class: 'tcol-link', type: 'button', onclick: fn, title: title || label, ...extra }, icon(ic), h('span', null, label));
  clear(column,
    h('nav', { class: 'tcol-links', 'aria-label': 'Places' },
      link('plus', 'New', () => openNewTask(), 'New task (Ctrl+N)', { 'aria-keyshortcuts': 'Control+N' }),
      link('search', 'Search', () => openPalette(), 'Search tasks, workspaces and commands (Ctrl+K)', { 'aria-keyshortcuts': 'Control+K' }),
      link('puzzle', 'Plugins', () => openSettings('plugins')),
      link('clock', 'Scheduled', () => openScheduled(), 'Tasks that run on a schedule')),
    h('div', { class: 'tcol-ws-head' }, h('span', null, 'Workspaces'),
      h('button', { class: 'tb-btn', type: 'button', title: 'New workspace: pick a folder', 'aria-label': 'New workspace', onclick: () => openNewWorkspace() }, icon('folderPlus'))),
    el.list,
    // Bottom left: who is using cuse on this PC, and Settings (an overlay).
    el.foot = h('div', { class: 'tcol-foot' },
      el.me = h('button', { class: 'tcol-me', type: 'button', title: 'Your profile and this PC (Settings › About)', onclick: () => openSettings('about') }),
      el.settings));
  // The task list resizes from its right edge; the width is kept on this device.
  const saved = (() => { try { return parseInt(localStorage.getItem('cuse.leftW'), 10); } catch { return 0; } })();
  if (saved >= 200 && saved <= 520) document.documentElement.style.setProperty('--left-w', `${saved}px`);
  const grip = h('div', { class: 'tcol-resize', role: 'separator', 'aria-orientation': 'vertical', 'aria-label': 'Resize the task list', tabindex: '0', title: 'Drag to resize; double-click to reset' });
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
  const drawMe = () => {
    const name = state.info?.user || 'You';
    const initials = name.split(/[\s._-]+/).filter(Boolean).slice(0, 2).map((x) => x[0].toUpperCase()).join('') || 'Y';
    const prof = state.info?.config?.profile;
    clear(el.me, h('span', { class: 'tcol-avatar', 'aria-hidden': 'true' }, initials),
      h('span', { class: 'tcol-me-text' }, h('span', { class: 'tcol-me-name' }, name), h('span', { class: 'tcol-me-sub' }, prof ? `Profile: ${prof}` : 'This PC')));
  };
  on(['info'], drawMe); drawMe();
  on(['workspaces'], schedule);
  on(['sessions', 'sessionsStatus', 'current', 'view', 'pinnedSessions', 'pending', 'events', 'runstatus'], schedule);
  on(['view', 'current', 'panels', 'history', 'sessions', 'runstatus'], renderBar);
  renderBar();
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
  // The rest by workspace (its folder), newest first inside; tasks from no kept workspace
  // go under their folder's own name. The filter box narrows which workspaces show.
  const spaces = new Map((state.workspaces || []).map((w) => [wsKey(w.folder), { name: w.name, folder: w.folder, rows: [] }]));
  for (const s of rest) {
    const k = wsKey(s.workdir || '');
    if (!spaces.has(k)) spaces.set(k, { name: s.workdir ? s.workdir.split(/[\\/]/).filter(Boolean).pop() : 'No workspace', folder: s.workdir || '', rows: [] });
    spaces.get(k).rows.push(s);
  }
  const q = (el.wsFilter?.value || '').trim().toLowerCase();
  const shown = [...spaces.values()].filter((w) => w.rows.length);
  const group = (name, rows, cls = '', title = null) => rows.length ? h('section', { class: `tgroup ${cls}`, 'aria-label': name },
    h('h3', { class: 'tgroup-head', title }, cls === 'ws' ? icon('folder') : null, h('span', null, name), cls ? h('span', { class: 'tgroup-n' }, String(rows.length)) : null), rows.map(row)) : null;
  if (q) {
    // Searching: every chat (live ones too) whose goal or workspace matches, by workspace.
    const hits = new Map();
    for (const s of sessions) {
      const k = wsKey(s.workdir || '');
      const w = spaces.get(k) || { name: s.workdir ? s.workdir.split(/[\\/]/).filter(Boolean).pop() : 'No workspace', folder: s.workdir || '' };
      if (!(String(s.goal || '').toLowerCase().includes(q) || w.name.toLowerCase().includes(q) || w.folder.toLowerCase().includes(q))) continue;
      if (!hits.has(k)) hits.set(k, { ...w, rows: [] });
      hits.get(k).rows.push(s);
    }
    clear(el.list, [...hits.values()].map((w) => group(w.name, w.rows, 'ws', w.folder)),
      hits.size ? null : h('p', { class: 'empty small' }, 'No chat or workspace matches.'));
    return;
  }
  clear(el.list,
    group('Needs you', need, 'need'),
    group('Running', live, 'live'),
    group('Pinned', pins),
    shown.map((w) => group(w.name, w.rows, 'ws', w.folder)),
    null);
  if (focusedId) el.list.querySelector(`.trow[data-id="${CSS.escape(focusedId)}"] .trow-main`)?.focus();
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
    h('span', { class: 'trow-preview' }, kind === 'stop' ? h('span', { class: 'trow-fail' }, icon('alert'), STATUS[s.status] || 'Failed') : kindGlyph(kind), s.scheduled ? h('span', { class: 'sched', title: 'Scheduled run' }, icon('clock')) : null, h('span', { class: 'trow-preview-text' }, preview)),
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
