// The right panel: Plan, Changes (with Undo), Details.
import { h, clear, button, iconButton, basename, clockTime, duration, money, count, STATUS, isLive, toMs, liveSeconds } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, run as runOf, currentSession, modeLabel } from '../store.js';
import { get, post, enc } from '../api.js';
import { planOf, skeleton, errorBox, refreshContext, termBlock } from './run.js';
import { toast, togglePanel, openTrace } from '../app.js';
import { openPreview } from './sheets.js';

const TOOL_WORD = { write_file: 'Written', edit_file: 'Edited', shell_run: 'Changed by a command', download: 'Downloaded' };
const TABS =[['plan', 'Plan'], ['changes', 'Changes'], ['artifacts', 'Artifacts'], ['context', 'Context'], ['terminal', 'Terminal'], ['details', 'Details']];
let el = {};

export function mountInspector(panel) {
  el.tabs = h('div', { class: 'tabs', role: 'tablist', 'aria-label': 'Inspector' });
  el.body = h('div', { class: 'insp-body', role: 'tabpanel' });
  clear(panel, h('div', { class: 'insp-head' }, el.tabs, iconButton('x', 'Hide the inspector (Ctrl+I)', () => togglePanel('right'))), el.body);
  el.tabs.addEventListener('keydown', (ev) => {
    const i = TABS.findIndex(([k]) => k === state.inspectorTab);
    if (ev.key === 'ArrowRight' || ev.key === 'ArrowLeft') {
      const n = TABS[(i + (ev.key === 'ArrowRight' ? 1 : TABS.length - 1)) % TABS.length][0];
      set({ inspectorTab: n });
      requestAnimationFrame(() => el.tabs.querySelector(`[data-tab="${n}"]`)?.focus());
    }
  });
  on(['inspectorTab', 'current', 'panels', 'view'], render);
  on(['plan', 'sessions', 'runstatus'], () => { if (!['changes', 'artifacts', 'context', 'terminal'].includes(state.inspectorTab)) render(); });
  on(['shell', 'events'], () => { if (state.inspectorTab === 'terminal') syncTerminal(); });
  on(['ctx'], () => { if (state.inspectorTab === 'context') render(); });
  on(['changes'], () => { if (state.inspectorTab === 'changes' || state.inspectorTab === 'artifacts') render(); });
}

function render() {
  if (!state.panels.right) return;
  clear(el.tabs, TABS.map(([k, label]) => h('button', {
    class: `tab${state.inspectorTab === k ? ' on' : ''}`, type: 'button', role: 'tab', id: `tab-${k}`, dataset: { tab: k },
    'aria-selected': String(state.inspectorTab === k), tabindex: state.inspectorTab === k ? '0' : '-1',
    onclick: () => set({ inspectorTab: k }),
  }, label)));
  el.body.setAttribute('aria-labelledby', `tab-${state.inspectorTab}`);
  if (!state.current || state.view !== 'run') return clear(el.body, h('p', { class: 'empty' }, 'Open a run to see its plan, changes and details.'));
  ({ plan, changes, artifacts, context, terminal, details })[state.inspectorTab]();
}

function plan() {
  const steps = planOf(state.current);
  const r = runOf(state.current);
  if (r.load !== 'ready') return clear(el.body, skeleton(4));
  if (!steps) return clear(el.body, h('p', { class: 'empty' }, 'No plan yet. The agent writes one as its first step.'));
  const done = steps.filter((s) => s.status === 'done' || s.status === 'completed').length;
  clear(el.body,
    h('p', { class: 'small muted' }, `${done} of ${steps.length} done`),
    h('ol', { class: 'plan' }, steps.map((s) => {
      const st = s.status === 'completed' ? 'done' : s.status;
      return h('li', { class: `plan-step ${st}` },
        h('span', { class: 'plan-mark', 'aria-label': st === 'done' ? 'Done' : st === 'in_progress' ? 'In progress' : 'Not started', role: 'img' }, st === 'done' ? icon('check') : null),
        h('span', null, s.text || ''));
    })));
}

// Every command of the run, in order, as one scrolling terminal: live ones from the store, finished ones from their results.
let term = null;   // { sid, root, follow, rows: Map<call id, block> }

function terminal() {
  const id = state.current;
  if (runOf(id).load !== 'ready') return clear(el.body, skeleton(3));
  const root = h('div', { class: 'term-all', tabindex: '0', role: 'log', 'aria-label': 'Commands of this run' });
  term = { sid: id, root, follow: true, rows: new Map(), empty: h('p', { class: 'empty' }, 'No commands yet.') };
  root.addEventListener('scroll', () => { term.follow = root.scrollHeight - root.scrollTop - root.clientHeight < 24; });
  clear(el.body, root);
  syncTerminal();
}

function syncTerminal() {
  if (!term || !el.body.contains(term.root) || term.sid !== state.current) return;
  const r = runOf(term.sid);
  if (r.load !== 'ready') return;
  const order = [];
  for (const e of r.events) if (e.type === 'tool' && e.name === 'shell_run' && e.call_id) order.push([e.call_id, e]);
  const seen = new Set(order.map(([c]) => c));
  for (const call of r.shells.keys()) if (!seen.has(call)) order.push([call, null]);
  if (!term.inner) { term.inner = h('div', { class: 'term-stack' }); term.root.append(term.inner); new ResizeObserver(() => { if (term.follow) term.root.scrollTop = term.root.scrollHeight; }).observe(term.inner); }
  for (const [call, e] of order) {
    if (term.rows.has(call)) continue;
    const shell = r.shells.get(call) || null;
    if (!shell && !e) continue;
    const b = termBlock({ sid: term.sid, call, shell, e, flat: true });
    term.rows.set(call, b);
    term.inner.append(b.root);
  }
  term.empty.remove();
  if (!term.rows.size) term.inner.append(term.empty);
}

async function changes() {
  const id = state.current;
  const r = runOf(id);
  if (r.changes === null) {
    clear(el.body, skeleton(3));
    try { r.changes = await get(`/api/sessions/${enc(id)}/changes`); r.changesError = ''; }
    catch (e) { r.changes = []; r.changesError = e.message; }
    if (state.current !== id || state.inspectorTab !== 'changes') return;
  }
  if (r.changesError) return clear(el.body, errorBox(`Changes could not be loaded. ${r.changesError}`, () => { r.changes = null; changes(); }));
  if (!r.changes.length) return clear(el.body, h('p', { class: 'empty' }, 'This run has not changed any files.'));
  const undo = async (n, btn) => {
    btn.disabled = true;
    try {
      const res = await post(`/api/sessions/${enc(id)}/undo`, n == null ? {} : { n });
      const restored = res?.restored || [];
      toast(restored.length ? `Restored ${restored.length === 1 ? basename(restored[0]) : `${restored.length} files`}.` : 'Nothing needed restoring.');
      r.changes = null; changes();
    } catch (e) { btn.disabled = false; toast(e.message, 'error'); }
  };
  const list = [...r.changes].sort((a, b) => b.n - a.n);
  const open = list.filter((c) => !c.undone).length;
  clear(el.body,
    h('div', { class: 'insp-row' }, h('span', { class: 'small muted' }, `${list.length} change${list.length === 1 ? '' : 's'}, newest first`), h('span', { class: 'spacer' }),
      open > 1 ? button('Undo all', (ev) => undo(null, ev.currentTarget), { kind: 'quiet small', icon: 'undo' }) : null),
    h('ul', { class: 'changes' }, list.map((c) => h('li', { class: `change${c.undone ? ' undone' : ''}` },
      h('div', { class: 'change-files' }, (c.paths || []).map((p) => h('div', { class: 'change-file', title: p }, icon('file'), h('span', { class: 'ell' }, basename(p)),
        iconButton('eye', `Preview ${basename(p)}`, () => openPreview(id, p))))),
      h('div', { class: 'change-meta' }, h('span', { class: 'small muted' }, `${TOOL_WORD[c.tool] || c.tool || 'Changed'} · ${clockTime(c.when)}`), h('span', { class: 'spacer' }),
        c.undone ? h('span', { class: 'small muted' }, 'Undone')
          : button('Undo', (ev) => undo(c.n, ev.currentTarget), { kind: 'quiet small', icon: 'undo', 'aria-label': `Undo change ${c.n} to ${(c.paths || []).map(basename).join(', ')}` }))))));
}

const HOW = { write_file: 'Written', edit_file: 'Edited', download: 'Downloaded', backup: 'Changed (backed up)', screenshot: 'Picture' };

function size(n) {
  if (n == null) return '';
  return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`;
}

async function artifacts() {
  const id = state.current;
  const r = runOf(id);
  if (r.artifacts == null) {
    clear(el.body, skeleton(3));
    try { r.artifacts = await get(`/api/sessions/${enc(id)}/artifacts`); r.artifactsError = ''; }
    catch (e) { r.artifacts = []; r.artifactsError = e.message; }
    if (state.current !== id || state.inspectorTab !== 'artifacts') return;
  }
  if (r.artifactsError) return clear(el.body, errorBox(`Artifacts could not be loaded. ${r.artifactsError}`, () => { r.artifacts = null; artifacts(); }));
  const s = currentSession() || {};
  const folders = [s.workdir, s.folder].filter(Boolean).map((f) => f.replace(/[\\/]+$/, '').toLowerCase());
  const parent = (p) => p.replace(/[\\/][^\\/]*$/, '');
  const list = r.artifacts;
  clear(el.body,
    h('div', { class: 'insp-row' }, h('span', { class: 'small muted' }, list.length ? `${list.length} file${list.length === 1 ? '' : 's'} this run made or changed` : ''), h('span', { class: 'spacer' }),
      iconButton('undo', 'Reload the list', () => { r.artifacts = null; artifacts(); })),
    list.length ? h('ul', { class: 'artifact-list', 'aria-label': 'Files this run made or changed' }, list.map((a) => h('li', { class: a.exists ? '' : 'gone' },
      h('div', { class: 'artifact-file' }, icon(a.image ? 'eye' : 'file'),
        h('span', { class: 'artifact-name' }, h('span', { class: 'ell mono', title: a.path }, a.name),
          h('span', { class: 'small muted' }, [HOW[a.how] || a.how, a.exists ? size(a.size) : 'no longer there'].filter(Boolean).join(' · ')))),
      h('div', { class: 'artifact-actions' },
        a.exists ? button('Preview', () => openPreview(id, a.path), { kind: 'quiet small', icon: 'eye', 'aria-label': `Preview ${a.name}` }) : null,
        a.exists && folders.includes(parent(a.path).toLowerCase())
          ? button('Show', () => post('/api/reveal', { path: parent(a.path) }).catch((e) => toast(e.message, 'error')), { kind: 'quiet small', icon: 'folder', 'aria-label': `Show the folder of ${a.name}` }) : null))))
      : h('p', { class: 'empty' }, 'This run has not made or changed any files.'),
    h('div', { class: 'insp-row' }, h('span', { class: 'spacer' }), button('Open trace', () => openTrace(id), { kind: 'quiet small', icon: 'branch' })));
}

// --- Context panel: what fills the model's context, the cache, Drop and Compact now (conversation.md, 2).

const KINDS = [['system', 'System prompt'], ['tools', 'Tools'], ['person', 'Your requests'], ['reminders', 'Reminders'],
  ['assistant', 'Replies'], ['tool_results', 'Tool results'], ['summaries', 'Summaries']];
let keepText = '', ctxNote = { id: null, text: '', bad: false };
const percent = (v) => `${Math.round(v > 1 ? v : v * 100)}%`;

function context() {
  const id = state.current;
  const r = runOf(id);
  const c = r.ctxData;
  if (!c) {
    if (r.ctxError) return clear(el.body, errorBox(`The context could not be loaded. ${r.ctxError}`, () => { r.ctxError = ''; refreshContext(id); render(); }));
    if (!r.ctxLoading) refreshContext(id);
    return clear(el.body, skeleton(4));
  }
  const used = c.used || 0;
  const scale = Math.max(c.limit || 0, used) || 1;
  const by = c.by_kind || {};
  const bar = h('div', { class: 'ctx-bar', role: 'img', 'aria-label': `${count(used)} of ${count(c.limit)} tokens in the context` },
    KINDS.map(([k], i) => h('span', { class: `ctx-seg s${i}`, style: `width:${((by[k] || 0) / scale * 100).toFixed(2)}%` })));
  const legend = h('ul', { class: 'ctx-legend' }, KINDS.map(([k, label], i) =>
    h('li', null, h('i', { class: `ctx-seg s${i}`, 'aria-hidden': 'true' }), h('span', null, label), h('span', { class: 'muted' }, count(by[k] || 0)))));
  const cache = [
    c.cached_last_call != null ? `${percent(c.cached_last_call)} of the last request was read from cache.` : null,
    c.cache_hit_turn != null ? `${percent(c.cache_hit_turn)} of this turn's input was read from cache.` : null,
    c.cache_hit_session != null ? `${percent(c.cache_hit_session)} over the whole task.` : null,
  ].filter(Boolean);
  const comp = c.compactions || {};
  const note = ctxNote.id === id && ctxNote.text ? h('p', { class: `small${ctxNote.bad ? ' error-text' : ' muted'}`, role: 'status' }, ctxNote.text) : null;
  const say = (text, bad = false) => { ctxNote = { id, text, bad }; };

  const act = async (btn, path, body, done) => {
    btn.disabled = true;
    try { say(done(await post(`/api/sessions/${enc(id)}/${path}`, body))); }
    catch (e) { say(e.message, true); }
    await refreshContext(id);           // the meter follows through the same refresh
    if (state.current === id && state.inspectorTab === 'context') render();
  };

  const largest = (c.largest || []).map((x) => {
    const b = button('Drop from context', (ev) => act(ev.currentTarget, 'drop', { seq: x.seq },
      (res) => `Dropped step ${x.step}: ${count(res.before)} to ${count(res.after)} tokens.`), { kind: 'quiet small' });
    return h('li', { class: 'ctx-big' }, h('span', { class: 'ctx-big-what' }, h('span', { class: 'mono' }, x.tool || 'result'), h('span', { class: 'small muted' }, `step ${x.step} · ${count(x.tokens)} tokens`)), b);
  });

  const keep = h('input', { class: 'input', type: 'text', value: keepText, placeholder: 'What to keep (optional)', 'aria-label': 'What the summary should keep' });
  keep.addEventListener('input', () => { keepText = keep.value; });
  const usd = c.compact_cost?.usd;
  const go = button('Compact now', (ev) => act(ev.currentTarget, 'compact', { keep: keep.value.trim() }, (res) => {
    if (res.queued) return 'Queued: the run compacts at its next step.';
    return res.stage ? `Compacted: ${count(res.before)} to ${count(res.after)} tokens.` : `Nothing to compact (${count(res.before)} tokens).`;
  }), { kind: 'primary small' });

  clear(el.body, h('div', { class: 'ctx-panel' },
    h('p', { class: 'small' }, h('strong', null, `${count(used)} of ${count(c.limit)} tokens`), c.running ? ' (the run is going)' : ''),
    bar, legend,
    h('h3', { class: 'label' }, 'Cache'),
    cache.length ? h('ul', { class: 'ctx-cache small' }, cache.map((t) => h('li', null, t))) : h('p', { class: 'small muted' }, 'No request has been made yet.'),
    h('p', { class: 'small muted' }, comp.count ? `Compacted ${comp.count} time${comp.count === 1 ? '' : 's'}, saving ${count(comp.saved || 0)} tokens.` : 'Not compacted yet.'),
    h('h3', { class: 'label' }, 'Largest results'),
    largest.length ? h('ul', { class: 'ctx-bigs' }, largest) : h('p', { class: 'small muted' }, 'No tool results yet.'),
    h('h3', { class: 'label' }, 'Compact'),
    h('p', { class: 'small muted' }, usd ? `The next request will cost about ${money(usd)} more because the cache restarts.` : 'The cache restarts after a compaction.'),
    h('div', { class: 'ctx-compact' }, keep, go),
    note));
}

function details() {
  const s = currentSession() || {};
  const r = runOf(state.current);
  const cfg = state.info?.config || {};
  const lim = cfg.limits || {};
  const model = s.model || [...r.events].reverse().find((e) => e.type === 'assistant' && e.model)?.model || (cfg.models?.driver || [])[0] || '—';
  const end = [...r.events].reverse().find((e) => e.type === 'end');
  let tokens = end?.usage ? (end.usage.prompt || 0) + (end.usage.completion || 0) : 0;
  if (!tokens) for (const e of r.events) if (e.type === 'assistant' && e.usage) tokens += (e.usage.prompt || 0) + (e.usage.completion || 0);
  const status = r.status || s.status;
  const secs = isLive(status) && s.started ? liveSeconds(s.started, status, s.paused) : s.seconds;
  const folder = s.workdir || state.info?.workdir;
  clear(el.body, h('dl', { class: 'details' },
    row('Status', STATUS[status] || status || '—'),
    row('Model', model, 'mono'),
    row('Mode', modeLabel(s.mode || cfg.mode)),
    h('div', { class: 'drow' }, h('dt', null, 'Working folder'), h('dd', null,
      h('span', { class: 'mono wrap' }, folder || '—'),
      folder ? button('Show in Explorer', () => post('/api/reveal', { path: folder }).catch((e) => toast(e.message, 'error')), { kind: 'link' }) : null)),
    row('Tools', (s.toolsets || cfg.toolsets || []).join(', ') || '—'),
    h('div', { class: 'drow' }, h('dt', null, 'Budget used'), h('dd', null,
      meter('Steps', s.steps || 0, lim.steps, (v) => String(v)),
      meter('Time', secs || 0, lim.seconds, (v) => duration(v)),
      meter('Tokens', tokens, lim.tokens, count))),
    row('Cost', s.cost != null ? money(s.cost) : '—'),
    row('Run', s.id || state.current, 'mono small')),
    contextBlock(state.current, r, isLive(status)));
}

// --- Context: what fills the model's context (loop.context_report), and Compact for a run not going.

const PARTS = [['system prompt', 'System prompt'], ['tool list', 'Tool list'], ['goal and first message', 'Goal'],
  ['history', 'History'], ['tool results', 'Tool results']];

function contextBlock(id, r, live) {
  const box = h('div', { class: 'ctx' });
  if (!r.context || Date.now() - (r.contextAt || 0) > 10000) {
    if (!r.contextLoading) {
      r.contextLoading = true;
      get(`/api/sessions/${enc(id)}/context`)
        .then((c) => { r.context = c; r.contextError = ''; })
        .catch((e) => { r.contextError = e.message; })
        .finally(() => { r.contextAt = Date.now(); r.contextLoading = false; if (state.current === id && state.inspectorTab === 'details') render(); });
    }
  }
  const c = r.context;
  if (!c) return clear(box, h('h3', { class: 'label' }, 'Context'), r.contextError ? h('p', { class: 'small error-text' }, r.contextError) : skeleton(1));
  const scale = Math.max(c.limit || 0, c.total || 0) || 1;
  const bar = h('div', { class: 'ctx-bar', role: 'img', 'aria-label': `${count(c.total)} of ${count(c.limit)} tokens in the context` },
    PARTS.map(([k], i) => h('span', { class: `ctx-seg s${i}`, style: `width:${(((c.parts || {})[k] || 0) / scale * 100).toFixed(2)}%` })));
  const legend = h('ul', { class: 'ctx-legend' }, PARTS.map(([k, label], i) =>
    h('li', null, h('i', { class: `ctx-seg s${i}`, 'aria-hidden': 'true' }), h('span', null, label), h('span', { class: 'muted' }, count((c.parts || {})[k] || 0)))));
  const said = h('p', { class: 'small muted', 'aria-live': 'polite' }, r.compacted || '');
  const keep = h('input', { class: 'input', type: 'text', placeholder: 'What to keep (optional)', 'aria-label': 'What the summary should keep' });
  const go = button('Compact', async () => {
    go.disabled = true; said.textContent = 'Compacting…';
    try {
      const res = await post(`/api/sessions/${enc(id)}/compact`, { keep: keep.value.trim() });
      r.compacted = res.queued ? 'Queued: the run compacts at its next step.' : res.stage ? `Compacted: ${count(res.before)} to ${count(res.after)} tokens.` : `Nothing to compact (${count(res.before)} tokens).`;
      r.context = null;
    } catch (e) { r.compacted = ''; toast(e.message, 'error'); }
    go.disabled = false;
    if (state.current === id && state.inspectorTab === 'details') render();
  }, { kind: 'quiet small', title: 'Summarise older messages so a resumed run starts with a smaller context' });
  return clear(box, h('h3', { class: 'label' }, 'Context'),
    h('p', { class: 'small' }, `${count(c.total)} of ${count(c.limit)} tokens (estimated)`), bar, legend,
    live ? h('p', { class: 'small muted' }, 'Compact is available when the run is not going.') : h('div', { class: 'ctx-compact' }, keep, go),
    said);
}

const row = (k, v, cls = '') => h('div', { class: 'drow' }, h('dt', null, k), h('dd', { class: cls }, String(v)));

function meter(label, value, max, fmt) {
  const pct = max ? Math.min(100, (value / max) * 100) : 0;
  return h('div', { class: 'meter' },
    h('div', { class: 'meter-text' }, h('span', null, label), h('span', { class: 'muted' }, max ? `${fmt(value)} of ${fmt(max)}` : fmt(value))),
    h('div', { class: `meter-bar${pct > 85 ? ' high' : ''}`, role: 'progressbar', 'aria-label': label, 'aria-valuemin': '0', 'aria-valuemax': String(max || 0), 'aria-valuenow': String(Math.round(value)) },
      h('span', { style: `width:${pct.toFixed(1)}%` })));
}
