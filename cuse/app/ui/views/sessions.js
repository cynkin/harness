// The left panel: New task, search, sessions by day, Settings. Hidden, it is a thin strip.
import { h, clear, iconButton, shortDate, dayGroup, statusDot, STATUS } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on } from '../store.js';
import { openNewTask, openSettings, refreshSessions } from '../app.js';
import { skeleton, errorBox } from './run.js';

let el = {};
let timer = null;

export function mountSessions(panel, strip) {
  el.search = h('input', { class: 'input search', type: 'search', placeholder: 'Search runs', 'aria-label': 'Search runs', 'aria-keyshortcuts': 'Control+F' });
  el.search.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => { set({ query: el.search.value.trim() }); refreshSessions(); }, 150);
  });
  el.search.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown') { ev.preventDefault(); el.list.querySelector('.srow')?.focus(); }
    if (ev.key === 'Escape' && el.search.value) { ev.stopPropagation(); el.search.value = ''; set({ query: '' }); refreshSessions(); }
  });
  el.list = h('nav', { class: 'slist', 'aria-label': 'Runs' });
  el.list.addEventListener('keydown', listKeys);
  clear(panel,
    h('div', { class: 'side-top' },
      h('button', { class: 'btn new-task', type: 'button', onclick: () => openNewTask(), 'aria-keyshortcuts': 'Control+N' }, icon('plus'), h('span', null, 'New task'), h('kbd', null, 'Ctrl N')),
      h('div', { class: 'search-wrap' }, icon('search'), el.search)),
    el.list,
    h('div', { class: 'side-bottom' },
      h('button', { class: 'btn quiet side-settings', type: 'button', onclick: openSettings }, icon('settings'), h('span', null, 'Settings'))));
  clear(strip,
    iconButton('plus', 'New task (Ctrl+N)', () => openNewTask()),
    h('span', { class: 'spacer' }),
    iconButton('settings', 'Settings', openSettings));
  on(['sessions', 'sessionsStatus', 'current', 'view'], render);
}

export const focusSearch = () => { el.search.focus(); el.search.select(); };

function render() {
  const { sessions, sessionsStatus } = state;
  if (sessionsStatus === 'loading' && !sessions.length) return clear(el.list, skeleton(6));
  if (sessionsStatus === 'error' && !sessions.length) return clear(el.list, errorBox(`Runs could not be loaded. ${state.sessionsError}`, refreshSessions));
  if (!sessions.length) {
    return clear(el.list, h('p', { class: 'empty' }, state.query ? `No runs match “${state.query}”.` : 'No runs yet. Start one with New task.'));
  }
  const groups = new Map();
  for (const s of sessions) {
    const g = dayGroup(s.started);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(s);
  }
  clear(el.list, [...groups].map(([name, rows]) => h('div', { class: 'sgroup', role: 'group', 'aria-label': name },
    h('h3', { class: 'sgroup-head' }, name),
    rows.map((s) => {
      const selected = s.id === state.current && state.view === 'run';
      return h('button', {
        class: `srow${selected ? ' selected' : ''}`, type: 'button', 'aria-current': selected ? 'page' : null,
        title: s.goal, onclick: () => set({ current: s.id, view: 'run' }),
      }, statusDot(s.status), h('span', { class: 'sgoal' }, s.goal), h('span', { class: 'stime' }, shortDate(s.started)),
      h('span', { class: 'sr-only' }, `, ${STATUS[s.status] || s.status}`));
    }))));
}

function listKeys(ev) {
  if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
  const rows = [...el.list.querySelectorAll('.srow')];
  const i = rows.indexOf(document.activeElement);
  if (i < 0) return;
  ev.preventDefault();
  const next = rows[i + (ev.key === 'ArrowDown' ? 1 : -1)];
  if (next) next.focus(); else if (ev.key === 'ArrowUp') el.search.focus();
}
