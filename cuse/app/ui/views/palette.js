// The command palette (Ctrl+K, Ctrl+F): tasks first, searched on the server with snippets, then
// commands. Up and Down move, Enter opens, ">" lists commands only. One sheet at a time.
import { h, clear, statusDot, shortDate, STATUS } from '../dom.js';
import { icon } from '../icons.js';
import { state, set } from '../store.js';
import { get, enc } from '../api.js';
import { openNewTask, openSettings, openHarness, togglePanel, setTheme, setSessionFilter, openTab, THEMES, openTask, nextNeedsYou } from '../app.js';
import { openShortcuts } from '../ui/shortcuts.js';
import { sheet, openDiagnostics } from './sheets.js';
import { stopCurrent, exportRun, previewOf } from './run.js';

const FILTERS = [['all', 'All'], ['needs_attention', 'Needs you'], ['live', 'Live'], ['finished', 'Finished']];

function matchesFilter(s) {
  if (state.sessionFilter === 'live') return s.status === 'running' || s.status === 'waiting';
  if (state.sessionFilter === 'needs_attention') return s.status === 'waiting' || s.status === 'doubted' || s.status === 'error' || s.status === 'out_of_budget';
  if (state.sessionFilter === 'finished') return !['running', 'waiting'].includes(s.status);
  return true;
}

function commands() {
  const cur = state.sessions.find((s) => s.id === state.current);
  return [
    ['New task', 'Ctrl N', () => openNewTask()],
    state.sessions.some((s) => s.status === 'waiting') ? ['Next task that needs you', 'Ctrl J', () => nextNeedsYou()] : null,
    ['Keyboard shortcuts', '?', () => openShortcuts()],
    ['Open Harness', 'Ctrl Shift H', () => openHarness()],
    ['Show or hide the task list', 'Ctrl B', () => togglePanel('left')],
    cur ? ['Show the overview', 'Alt 1', () => openTab('overview')] : null,
    cur ? ['Show the activity', 'Alt 2', () => openTab('activity')] : null,
    cur ? ['Show the technical view', 'Ctrl I', () => openTab('technical')] : null,
    cur ? ['Show the files', 'Alt 4', () => openTab('files')] : null,
    cur ? ['Stop the run', 'Ctrl .', () => stopCurrent()] : null,
    cur ? ['Duplicate current task', '', () => openNewTask(cur.goal || '')] : null,
    cur ? ['Export current task (Markdown)', '', () => exportRun(state.current, 'md')] : null,
    cur ? ['Export current task (event log JSON)', '', () => exportRun(state.current, 'json')] : null,
    ['Run diagnostics', '', () => openDiagnostics()],
    ['Settings', 'Ctrl ,', () => openSettings()],
    ['Settings: models and keys', '', () => openSettings('models')],
    ['Settings: permissions', '', () => openSettings('permissions')],
    ['Theme: follow the system', '', () => setTheme('system')],
    ...THEMES.map((t) => [`Theme: ${t.replace('-', ' ')}`, '', () => setTheme(t)]),
  ].filter(Boolean);
}

export function openPalette() {
  const input = h('input', { class: 'palette-input', type: 'text', placeholder: 'Search tasks, or type > for commands', 'aria-label': 'Search tasks and commands', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'palette-list', autofocus: true, spellcheck: 'false' });
  const chips = h('div', { class: 'pal-filters', role: 'group', 'aria-label': 'Show tasks' });
  const list = h('ul', { class: 'palette-list', id: 'palette-list', role: 'listbox', 'aria-label': 'Results' });
  let items = [], sel = 0, found = null, timer = null, asked = '';

  const drawChips = () => clear(chips, FILTERS.map(([k, label]) => h('button', {
    class: `pal-chip${state.sessionFilter === k ? ' on' : ''}`, type: 'button', 'aria-pressed': String(state.sessionFilter === k),
    onclick: () => { setSessionFilter(k); drawChips(); draw(); input.focus(); },
  }, label)));

  // The server's search finds words inside a task (snippets); the goal match is local and instant.
  const search = (q) => {
    clearTimeout(timer);
    if (!q || q.startsWith('>')) { found = null; return; }
    timer = setTimeout(async () => {
      asked = q;
      try { const rows = await get(`/api/sessions?q=${enc(q)}`); if (asked === q && input.value.trim() === q) { found = rows; draw(); } }
      catch { /* the local match stands */ }
    }, 160);
  };

  const draw = () => {
    const raw = input.value.trim();
    const onlyCmds = raw.startsWith('>');
    const q = (onlyCmds ? raw.slice(1) : raw).trim().toLowerCase();
    const cmds = commands().filter(([t]) => !q || t.toLowerCase().includes(q)).map(([t, k, fn]) => ({ t, k, fn, kind: 'action' }));
    let tasks = [];
    if (!onlyCmds) {
      const byId = new Map();
      for (const s of state.sessions) if (matchesFilter(s) && (!q || s.goal.toLowerCase().includes(q))) byId.set(s.id, { s, snips: null });
      for (const s of found || []) if (matchesFilter(s)) byId.set(s.id, { s: state.sessions.find((x) => x.id === s.id) || s, snips: s.snippets });
      tasks = [...byId.values()].slice(0, q ? 30 : 8)
        .map(({ s, snips }) => ({ t: s.goal, k: shortDate(s.started), s, snips, fn: () => openTask(s.id, { focus: true }), kind: 'run' }));
    }
    items = [...tasks, ...(q || onlyCmds ? cmds : cmds.slice(0, 6))];
    sel = Math.min(sel, Math.max(0, items.length - 1));
    let i = -1;
    const opt = (it) => {
      i++;
      const n = i;
      return h('li', {
        id: `pal-${n}`, role: 'option', 'aria-selected': String(n === sel), class: `pal-item ${it.kind}${n === sel ? ' on' : ''}`,
        onmousemove: () => { if (sel !== n) { sel = n; mark(); } }, onclick: () => choose(n),
      },
      it.kind === 'run' ? statusDot(it.s.status) : icon('chevronRight'),
      h('span', { class: 'pal-text' }, h('span', { class: 'pal-title ell' }, it.t),
        it.kind === 'run' ? h('span', { class: 'pal-sub ell' }, it.snips?.length ? snippet(it.snips.find(Boolean) || '') : `${STATUS[it.s.status] || ''} · ${previewOf(it.s)}`) : null),
      it.k ? h('span', { class: 'pal-key' }, it.k) : null);
    };
    const runs = items.filter((x) => x.kind === 'run'), acts = items.filter((x) => x.kind === 'action');
    clear(list,
      runs.length ? h('li', { class: 'pal-group', role: 'presentation' }, q ? 'Tasks' : 'Recent tasks') : null, runs.map(opt),
      acts.length ? h('li', { class: 'pal-group', role: 'presentation' }, 'Commands') : null, acts.map(opt),
      !items.length ? h('li', { class: 'empty' }, 'Nothing matches.') : null);
    input.setAttribute('aria-activedescendant', items.length ? `pal-${sel}` : '');
  };
  const mark = () => list.querySelectorAll('.pal-item').forEach((li, n) => { li.classList.toggle('on', n === sel); li.setAttribute('aria-selected', String(n === sel)); if (n === sel) li.scrollIntoView({ block: 'nearest' }); });
  const choose = (n) => { const it = items[n]; if (!it) return; s.close(); it.fn(); };
  input.addEventListener('input', () => { sel = 0; draw(); search(input.value.trim()); });
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown') { ev.preventDefault(); sel = Math.min(items.length - 1, sel + 1); mark(); input.setAttribute('aria-activedescendant', `pal-${sel}`); }
    if (ev.key === 'ArrowUp') { ev.preventDefault(); sel = Math.max(0, sel - 1); mark(); input.setAttribute('aria-activedescendant', `pal-${sel}`); }
    if (ev.key === 'Enter') { ev.preventDefault(); choose(sel); }
  });
  drawChips(); draw();
  const s = sheet({ label: 'Search tasks and commands', cls: 'palette', body: h('div', null, h('div', { class: 'palette-top' }, icon('search'), input), chips, list,
    h('div', { class: 'pal-foot' }, h('span', null, h('kbd', null, '↑'), h('kbd', null, '↓'), ' move'), h('span', null, h('kbd', null, 'Enter'), ' open'), h('span', null, h('kbd', null, '>'), ' commands'), h('span', null, h('kbd', null, 'Esc'), ' close'))) });
}

// A search snippet: the index marks matched words as [word]; they are drawn bold, the rest as
// plain text. Every piece is a text node: a snippet is the run's own text, never markup.
function snippet(text) {
  const parts = String(text).split(/\[([^\[\]]*)\]/);
  return h('span', null, parts.map((p, i) => (i % 2 ? h('b', null, p) : p)));
}
