// The left panel: New task, search, sessions by day, Settings. Hidden, it is a thin strip.
import { h, clear, iconButton, shortDate, dayGroup, statusDot, STATUS } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on } from '../store.js';
import { openNewTask, openSettings, openHarness, refreshSessions, setSessionFilter, togglePinnedSession } from '../app.js';
import { skeleton, errorBox } from './run.js';

let el = {};
const FILTERS = [['all', 'All'], ['live', 'Live'], ['needs_attention', 'Needs you'], ['finished', 'Finished']];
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
  el.filters = h('div', { class: 'session-filters', role: 'group', 'aria-label': 'Filter runs' },
    FILTERS.map(([key, label]) => h('button', { class: 'session-filter', type: 'button', dataset: { filter: key }, onclick: () => setSessionFilter(key) }, label)));
  el.list.addEventListener('keydown', listKeys);
  clear(panel,
    h('div', { class: 'side-top' },
      h('button', { class: 'btn new-task', type: 'button', onclick: () => openNewTask(), 'aria-keyshortcuts': 'Control+N' }, icon('plus'), h('span', null, 'New task'), h('kbd', null, 'Ctrl N')),
      h('div', { class: 'search-wrap' }, icon('search'), el.search),
      el.filters),
    el.list,
    h('div', { class: 'side-bottom' },
      h('button', { class: 'btn quiet side-settings', type: 'button', onclick: openHarness }, icon('gauge'), h('span', null, 'Harness')),
      h('button', { class: 'btn quiet side-settings', type: 'button', onclick: openSettings }, icon('settings'), h('span', null, 'Settings'))));
  clear(strip,
    iconButton('plus', 'New task (Ctrl+N)', () => openNewTask()),
    h('span', { class: 'spacer' }),
    iconButton('gauge', 'Open Harness workspace', openHarness),
    iconButton('settings', 'Settings', openSettings));
  on(['sessions', 'sessionsStatus', 'current', 'view', 'sessionFilter', 'pinnedSessions'], render);
}

export const focusSearch = () => { el.search.focus(); el.search.select(); };

function render() {
  const { sessions, sessionsStatus } = state;
  for (const b of el.filters.children) {
    const on = b.dataset.filter === state.sessionFilter;
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', String(on));
  }
  if (sessionsStatus === 'loading' && !sessions.length) return clear(el.list, skeleton(6));
  if (sessionsStatus === 'error' && !sessions.length) return clear(el.list, errorBox(`Runs could not be loaded. ${state.sessionsError}`, refreshSessions));
  const shown = sessions.filter(matchesFilter);
  if (!shown.length) {
    const label = FILTERS.find(([k]) => k === state.sessionFilter)?.[1];
    return clear(el.list, h('p', { class: 'empty' }, state.query ? `No runs match “${state.query}”.`
      : sessions.length ? `No runs under ${label}. Choose All to see every run.` : 'No runs yet. Start one with New task.'));
  }
  const groups = new Map();
  const pinned = new Set(state.pinnedSessions || []);
  const pinnedRows = shown.filter((s) => pinned.has(s.id));
  for (const s of shown.filter((s) => !pinned.has(s.id))) {
    const g = dayGroup(s.started);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(s);
  }
  clear(el.list,
    pinnedRows.length ? h('div', { class: 'sgroup', role: 'group', 'aria-label': 'Pinned' }, h('h3', { class: 'sgroup-head' }, 'Pinned'), pinnedRows.map(sessionRow)) : null,
    [...groups].map(([name, rows]) => h('div', { class: 'sgroup', role: 'group', 'aria-label': name },
    h('h3', { class: 'sgroup-head' }, name),
    rows.map(sessionRow))));
}

function matchesFilter(s) {
  if (state.sessionFilter === 'live') return s.status === 'running' || s.status === 'waiting';
  if (state.sessionFilter === 'needs_attention') return s.status === 'waiting' || s.status === 'doubted' || s.status === 'error' || s.status === 'out_of_budget';
  if (state.sessionFilter === 'finished') return !['running', 'waiting'].includes(s.status);
  return true;
}

function sessionRow(s) {
  const selected = s.id === state.current && state.view === 'run';
  const pinned = (state.pinnedSessions || []).includes(s.id);
  // The notch on the row's left edge says the run's state; a run waiting on the person says so in words.
  return h('div', { class: `srow-wrap st-${s.status || 'none'}${selected ? ' selected' : ''}` },
    h('button', {
      class: 'srow', type: 'button', 'aria-current': selected ? 'page' : null,
      title: `${s.goal}
${STATUS[s.status] || s.status || ''}, ${shortDate(s.started)}`, onclick: () => set({ current: s.id, view: 'run' }),
    }, statusDot(s.status), h('span', { class: 'sgoal' }, s.goal),
    s.scheduled ? h('span', { class: 'sched', title: 'Scheduled run', 'aria-label': 'Scheduled run' }, icon('clock')) : null,
    // The name gets the width; the time is in the tooltip and the day heading. Only a run that
    // wants something from the person says so in words.
    s.status === 'waiting' ? h('span', { class: 'sneeds', 'aria-hidden': 'true' }, 'Needs you')
      : s.status === 'doubted' ? h('span', { class: 'sflag', 'aria-hidden': 'true' }, 'Doubted')
      : s.status === 'error' ? h('span', { class: 'sflag', 'aria-hidden': 'true' }, 'Failed') : null,
    h('span', { class: 'sr-only' }, `, ${STATUS[s.status] || s.status}`)),
    state.query && s.snippets?.length ? h('div', { class: 'ssnips' }, s.snippets.filter(Boolean).slice(0, 2).map(snippet)) : null,
    h('button', { class: `pin-run${pinned ? ' on' : ''}`, type: 'button', 'aria-label': `${pinned ? 'Unpin' : 'Pin'} ${s.goal}`, title: pinned ? 'Unpin run' : 'Pin run', 'aria-pressed': String(pinned), onclick: () => togglePinnedSession(s.id) }, icon('pin')));
}

// A search snippet: the index marks matched words as [word]; they are drawn bold, the rest as
// plain text. Every piece is a text node: a snippet is the run's own text, never markup.
function snippet(text) {
  const parts = String(text).split(/\[([^\[\]]*)\]/);
  return h('div', { class: 'ssnip small muted' }, parts.map((p, i) => (i % 2 ? h('b', null, p) : p)));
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
