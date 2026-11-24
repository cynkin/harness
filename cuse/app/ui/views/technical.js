// Technical (level 3, docs/designs/app-v3.md): raw steps with arguments and results, every command
// as a terminal, the context (Drop, Compact), and usage: tokens, reasoning, cache, cost, budget.
import { h, clear, button, duration, money, count, STATUS, isLive, liveSeconds, toMs } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, run as runOf, currentSession, modeLabel } from '../store.js';
import { post, enc } from '../api.js';
import { summarize, noteText } from '../summary.js';
import { openTrace, toast } from '../app.js';
import { termBlock, block, skeleton, errorBox, refreshContext, totals, pct } from './run.js';

// The sections, stacked: [key, name], each with its icon.
const PARTS = [['events', 'Raw events'], ['terminal', 'Commands']];
const PART_ICON = { events: 'list', terminal: 'terminal' };
const PAGE = 300;

/**
 * The technical view of one run: its sections stacked, each one opening and closing on its own, so
 * raw events and commands can be read together (docs/designs/app-v3.md, "One strip"). Usage and
 * context live in Details (detailsParts). sync() follows new events; focus(seq) opens one step.
 */
export function createTechnical(sid) {
  const r = runOf(sid);
  const steps = stepsView(sid), cmds = commandsView(sid);
  const part = (key, ic, label, body) => {
    const d = h('details', { class: 'tech-part', open: openParts[key] !== false, dataset: { part: key } },
      h('summary', { class: 'tech-part-head', title: label }, icon(ic), h('span', { class: 'sr-only' }, label), h('span', { class: 'tech-part-name', 'aria-hidden': 'true' }, label)),
      body);
    d.addEventListener('toggle', () => { openParts[key] = d.open; });
    return d;
  };
  const root = h('div', { class: 'tech' }, PARTS.map(([key, label]) => part(key, PART_ICON[key], label, key === 'events' ? steps.root : cmds.root)));
  const handle = {
    root,
    draw() { steps.sync(); cmds.sync(); },
    sync() { if (r.load !== 'ready') return; steps.sync(); cmds.sync(); },
    focus(seq) {
      const d = root.querySelector('[data-part="events"]');
      d.open = true;
      requestAnimationFrame(() => steps.open(seq));
    },
    ctx() {},
    stream() { steps.stream(); },
  };
  return handle;
}
const openParts = {};

/** Usage and context, for the Details pane: each fills its own element. */
export function detailsParts(sid) {
  const usage = h('div', { class: 'det-usage' });
  const ctx = h('div', { class: 'det-ctx' });
  usageView(sid, usage);
  contextView(sid, ctx);
  return { usage, ctx };
}

// --- Steps: every event that matters, raw ---

function stepsView(sid) {
  const r = runOf(sid);
  const more = h('div', { class: 'more-slot' });
  const list = h('ol', { class: 'raw' });
  const live = h('div', { class: 'raw-live' });
  const streamBox = h('div', { class: 'raw-stream', hidden: true });
  const root = h('div', null, more, list, live, streamBox);
  let first = Math.max(0, r.events.length - PAGE), done = first, n = countTools(r, first);
  const liveRows = new Map();
  const drawMore = () => { clear(more); if (first > 0) more.append(h('button', { class: 'more', type: 'button', onclick: () => earlier() }, `Show ${Math.min(PAGE, first)} earlier events (${first} hidden)`)); };
  function earlier(to = Math.max(0, first - PAGE)) {
    const frag = document.createDocumentFragment();
    const ctx = { n: countTools(r, to) };
    for (let i = to; i < first; i++) { const row = rawRow(r.events[i], ctx, sid); if (row) frag.append(row); }
    list.prepend(frag); first = to; drawMore();
  }
  drawMore();
  return {
    root,
    sync() {
      if (r.load !== 'ready') return;
      const frag = document.createDocumentFragment();
      const ctx = { n };
      for (; done < r.events.length; done++) { const row = rawRow(r.events[done], ctx, sid); if (row) frag.append(row); }
      n = ctx.n;
      list.append(frag);
      // A command running with no step yet shows live at the end.
      const claimed = new Set(r.events.filter((e) => e.type === 'tool' && e.call_id).map((e) => e.call_id));
      for (const [call, sh] of r.shells) {
        const have = liveRows.get(call);
        if (claimed.has(call)) { if (have) { have.root.remove(); liveRows.delete(call); } continue; }
        if (!have) { const b = termBlock({ sid, call, shell: sh }); liveRows.set(call, b); live.append(b.root); }
      }
      this.stream();
    },
    stream() {
      const s = r.stream;
      const text = s && (s.reasoning || s.tool ? `${s.tool ? `Calling ${s.tool}\n` : ''}${s.reasoning || ''}` : '');
      streamBox.hidden = !text;
      if (text) clear(streamBox, h('span', { class: 'raw-label' }, 'Model, live'), h('pre', { class: 'mono code' }, text.slice(-1500)));
    },
    open(seq) {
      const i = r.events.findIndex((e) => e.seq === seq);
      if (i >= 0 && i < first) earlier(i);
      const row = list.querySelector(`[data-seq="${seq}"]`);
      if (!row) return;
      const b = row.querySelector('.raw-line');
      if (b && b.getAttribute('aria-expanded') !== 'true') b.click();
      row.scrollIntoView({ block: 'start' });
      row.classList.add('flash');
      b?.focus({ preventScroll: true });
    },
  };
}

function countTools(r, upto) {
  let n = 0;
  for (let i = 0; i < upto; i++) if (r.events[i].type === 'tool' && r.events[i].name !== 'finish') n++;
  return n;
}

function rawRow(e, ctx, sid) {
  const r = runOf(sid);
  if (e.type === 'tool') {
    const no = e.name === 'finish' ? '' : String(++ctx.n);
    const s = summarize(e.name, e.args, e.content, e.data);
    const fill = (body) => {
      const args = e.args && Object.keys(e.args).length ? JSON.stringify(e.args, null, 2) : '';
      const content = typeof e.content === 'string' ? e.content : JSON.stringify(e.content, null, 2);
      const streamed = e.name === 'shell_run' && e.call_id ? r.shells.get(e.call_id) : null;
      body.append(
        args ? block('Arguments', args) : null,
        e.name === 'shell_run' ? termBlock({ sid, call: e.call_id, shell: streamed, e: streamed ? null : e }).root
          : block(e.ok === false ? 'Result (failed)' : 'Result', content || '(nothing returned)'),
        h('div', { class: 'raw-actions' }, button('Open trace', () => openTrace(sid, e.seq), { kind: 'quiet small', icon: 'branch' })));
    };
    return expandable(e, [
      h('span', { class: 'raw-n' }, no),
      h('span', { class: `raw-name mono${e.ok === false ? ' bad' : ''}` }, e.name),
      h('span', { class: 'raw-sum ell' }, s.text),
      e.ok === false ? h('span', { class: 'raw-tag bad' }, 'failed') : e.changed === false ? h('span', { class: 'raw-tag' }, 'no change') : e.changed ? h('span', { class: 'raw-tag' }, 'changed') : null,
      h('span', { class: 'raw-t' }, e.seconds >= 0.05 ? duration(e.seconds) : ''),
    ], fill, e.name === 'shell_run' && r.shells.has(e.call_id));
  }
  if (e.type === 'assistant') {
    const u = e.usage || {};
    const text = (e.message?.content || '').trim();
    return expandable(e, [
      h('span', { class: 'raw-n' }, ''),
      h('span', { class: 'raw-name mono model' }, e.model || 'model'),
      h('span', { class: 'raw-sum ell' }, `${count((u.prompt || 0))} in · ${count(u.completion || 0)} out${u.cached ? ` · ${count(u.cached)} cached` : ''}${u.reasoning ? ` · ${count(u.reasoning)} reasoning` : ''}`),
      h('span', { class: 'raw-t' }, e.seconds ? duration(e.seconds) : ''),
    ], text ? (body) => body.append(block('Reply', text)) : null);
  }
  if (e.type === 'end') {
    const u = e.usage || {};
    return h('li', { class: 'raw-row raw-end', dataset: { seq: e.seq } },
      h('span', { class: 'raw-name' }, `end: ${STATUS[e.status] || e.status}`),
      h('span', { class: 'raw-sum' }, [`check ${e.verified || 'none'}`, e.steps != null ? `${e.steps} steps` : '', duration(e.seconds), u.cost != null ? money(u.cost) : ''].filter(Boolean).join(' · ')));
  }
  if (e.type === 'approval') {
    return expandable(e, [h('span', { class: 'raw-n' }, ''), h('span', { class: 'raw-name mono' }, `gate: ${e.verdict}${e.answer ? ` → ${e.answer}` : ''}`),
      h('span', { class: 'raw-sum ell' }, `${e.tool || ''} ${e.kind ? `(${e.kind})` : ''} ${e.reason || ''}`)], (body) => body.append(block('Decision', JSON.stringify(e, null, 2))));
  }
  if (['user', 'change', 'start'].includes(e.type) || (e.type === 'checkpoint')) {
    if (e.type === 'change') return h('li', { class: 'raw-row raw-note', dataset: { seq: e.seq } }, h('span', { class: 'raw-name mono' }, `change ${e.n ?? ''}`), h('span', { class: 'raw-sum ell' }, `${e.tool || ''}: ${(e.paths || []).join(', ')}`));
    return null;
  }
  // Harness notes: reminders, compaction, retries, system text, verify, project settings.
  const text = e.type === 'pause' ? (e.on ? 'paused' : 'resumed') : noteText(e);
  const detail = e.content || e.summary || e.note || (e.stubs ? Object.values(e.stubs).join('\n') : '') || e.reason || (e.ignored || []).join('\n') || '';
  return expandable(e, [h('span', { class: 'raw-n' }, ''), h('span', { class: 'raw-name mono note' }, e.type), h('span', { class: 'raw-sum ell' }, text)],
    detail ? (body) => body.append(block('Detail', String(detail))) : null);
}

function expandable(e, cells, fill, live = false) {
  const body = h('div', { class: 'raw-body', hidden: true });
  // Five columns on every row (number, name, summary, tag, time), so the rows line up.
  cells = cells.slice(0, 3).concat([cells[3] || h('span'), cells[4] || h('span', { class: 'raw-t' })]);
  if (cells.length === 5 && cells[3]?.classList?.contains('raw-t')) cells = [cells[0], cells[1], cells[2], h('span'), cells[3]];
  const line = h('button', { class: 'raw-line', type: 'button', 'aria-expanded': 'false', disabled: !fill }, cells, h('span', { class: 'raw-chev' }, icon(fill ? 'chevronRight' : 'dot')));
  if (fill) line.addEventListener('click', () => {
    const open = line.getAttribute('aria-expanded') !== 'true';
    line.setAttribute('aria-expanded', String(open));
    if (open && !body.firstChild) fill(body);
    body.hidden = !open;
  });
  const row = h('li', { class: 'raw-row', dataset: { seq: e.seq } }, line, body);
  if (live) { line.click(); }        // a command still streaming stays open
  return row;
}

// --- Commands: every command of the run, in order, as one terminal ---

function commandsView(sid) {
  const r = runOf(sid);
  const stack = h('div', { class: 'term-stack' });
  const emptyP = h('p', { class: 'empty' }, 'No commands yet.');
  const root = h('div', { class: 'term-all', role: 'log', 'aria-label': 'Commands of this run' }, stack);
  const rows = new Map();
  return {
    root,
    sync() {
      if (r.load !== 'ready') return;
      const order = [];
      for (const e of r.events) if (e.type === 'tool' && e.name === 'shell_run' && e.call_id) order.push([e.call_id, e]);
      const seen = new Set(order.map(([c]) => c));
      for (const call of r.shells.keys()) if (!seen.has(call)) order.push([call, null]);
      for (const [call, e] of order) {
        if (rows.has(call)) continue;
        const shell = r.shells.get(call) || null;
        if (!shell && !e) continue;
        const b = termBlock({ sid, call, shell, e, flat: true });
        rows.set(call, b);
        stack.append(b.root);
      }
      emptyP.remove();
      if (!rows.size) stack.append(emptyP);
    },
  };
}

// --- Context: what fills the model's context, the cache, Drop and Compact now (conversation.md, 2) ---

const KINDS = [['system', 'System prompt'], ['tools', 'Tools'], ['person', 'Your requests'], ['reminders', 'Reminders'],
  ['assistant', 'Replies'], ['tool_results', 'Tool results'], ['summaries', 'Summaries']];
let keepText = '', ctxNote = { id: null, text: '', bad: false };

function contextView(id, body) {
  const r = runOf(id);
  const c = r.ctxData;
  if (!c) {
    if (r.ctxError) return clear(body, errorBox(`The context could not be loaded. ${r.ctxError}`, () => { r.ctxError = ''; refreshContext(id); contextView(id, body); }));
    if (!r.ctxLoading) refreshContext(id);
    return clear(body, skeleton(4));
  }
  const used = c.used || 0;
  const scale = Math.max(c.limit || 0, used) || 1;
  const by = c.by_kind || {};
  const bar = h('div', { class: 'ctx-bar', role: 'img', 'aria-label': `${count(used)} of ${count(c.limit)} tokens in the context` },
    KINDS.map(([k], i) => h('span', { class: `ctx-seg s${i}`, style: `width:${((by[k] || 0) / scale * 100).toFixed(2)}%` })));
  const legend = h('ul', { class: 'ctx-legend' }, KINDS.map(([k, label], i) =>
    h('li', null, h('i', { class: `ctx-seg s${i}`, 'aria-hidden': 'true' }), h('span', null, label), h('span', { class: 'muted num' }, count(by[k] || 0)))));
  const cache = [
    c.cached_last_call != null ? `${pct(c.cached_last_call)} of the last request was read from cache.` : null,
    c.cache_hit_turn != null ? `${pct(c.cache_hit_turn)} of this turn's input was read from cache.` : null,
    c.cache_hit_session != null ? `${pct(c.cache_hit_session)} over the whole task.` : null,
  ].filter(Boolean);
  const comp = c.compactions || {};
  const note = ctxNote.id === id && ctxNote.text ? h('p', { class: `small${ctxNote.bad ? ' error-text' : ' muted'}`, role: 'status' }, ctxNote.text) : null;
  const say = (text, bad = false) => { ctxNote = { id, text, bad }; };
  const act = async (btn, path, payload, done) => {
    btn.disabled = true;
    try { say(done(await post(`/api/sessions/${enc(id)}/${path}`, payload))); }
    catch (e) { say(e.message, true); }
    await refreshContext(id);
    if (state.current === id && body.isConnected) contextView(id, body);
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
  }), { kind: 'primary' });
  clear(body, h('div', { class: 'tech-grid' },
    h('section', { class: 'tech-sec' },
      h('p', { class: 'tech-big num' }, `${count(used)}`, h('span', { class: 'muted' }, ` of ${count(c.limit)} tokens`), c.running ? h('span', { class: 'small muted' }, ' (the run is going)') : null),
      bar, legend),
    h('section', { class: 'tech-sec' }, h('h3', { class: 'tech-h' }, 'Cache'),
      cache.length ? h('ul', { class: 'ctx-cache small' }, cache.map((t) => h('li', null, t))) : h('p', { class: 'small muted' }, 'No request has been made yet.'),
      h('p', { class: 'small muted' }, comp.count ? `Compacted ${comp.count} time${comp.count === 1 ? '' : 's'}, saving ${count(comp.saved || 0)} tokens.` : 'Not compacted yet.')),
    h('section', { class: 'tech-sec' }, h('h3', { class: 'tech-h' }, 'Largest results'),
      largest.length ? h('ul', { class: 'ctx-bigs' }, largest) : h('p', { class: 'small muted' }, 'No tool results yet.')),
    h('section', { class: 'tech-sec' }, h('h3', { class: 'tech-h' }, 'Compact'),
      h('p', { class: 'small muted' }, usd ? `The next request will cost about ${money(usd)} more because the cache restarts.` : 'The cache restarts after a compaction.'),
      h('div', { class: 'ctx-compact' }, keep, go), note)));
}

// --- Usage and run details ---

function usageView(id, body) {
  const s = currentSession() || {};
  const r = runOf(id);
  const cfg = state.info?.config || {};
  const lim = cfg.limits || {};
  const t = totals(r);
  let tokens = t.tokens;
  if (!tokens) for (const e of r.events) if (e.type === 'assistant' && e.usage) tokens += (e.usage.prompt || 0) + (e.usage.completion || 0);
  const status = r.status || s.status;
  const secs = isLive(status) && s.started ? liveSeconds(s.started, status, s.paused) : s.seconds;
  const model = s.model || [...r.events].reverse().find((e) => e.type === 'assistant' && e.model)?.model || (cfg.models?.driver || [])[0] || '—';
  const folder = s.workdir || state.info?.workdir;
  const ends = r.events.filter((e) => e.type === 'end');
  const row = (k, v, cls = '') => h('div', { class: 'drow' }, h('dt', null, k), h('dd', { class: cls }, String(v)));
  // Details: a clean summary of the run, grouped (Task, Setup, Usage), then the usage figures.
  const start = r.events.find((e) => e.type === 'start') || {};
  const last = ends[ends.length - 1];
  const verified = last?.verified ? String(last.verified).split('\n')[0] : '';
  const startedAt = s.started ? new Date(toMs(s.started)) : null;
  const endedAt = !isLive(status) && last?.t ? new Date(toMs(last.t)) : null;
  const roles = Object.entries(cfg.models || {}).map(([k, v]) => [k, k === 'driver' ? (start.model || model) : (v || [])[0]]).filter(([, v]) => v);
  const ticks = [start.sign_ins === true ? 'Sign-ins on' : '', start.admin === true ? 'Administrator on' : '', start.bot_checks === true ? 'Bot checks on' : ''].filter(Boolean);
  const nTasks = r.tasks?.length || 0;
  const summary = h('div', { class: 'det-summary' },
    h('section', { class: 'det-group' }, h('h3', { class: 'det-h' }, 'Task'),
      h('dl', { class: 'details' },
        row('Goal', s.goal || start.goal || '—'),
        row('Status', STATUS[status] || status || '—'),
        verified ? row('Check', verified) : null,
        row('Started', startedAt ? startedAt.toLocaleString() : '—'),
        endedAt ? row('Ended', endedAt.toLocaleString()) : null,
        row('Duration', duration(secs) || '—'),
        row('Steps', String((t.turns ? t.steps : s.steps) ?? '—')),
        nTasks ? row('Background tasks', String(nTasks)) : null)),
    h('section', { class: 'det-group' }, h('h3', { class: 'det-h' }, 'Setup'),
      h('dl', { class: 'details' },
        row('Mode', modeLabel(start.mode || s.mode || cfg.mode)),
        start.profile || s.profile ? row('Profile', start.profile || s.profile) : null,
        ...(roles.length ? roles.map(([k, v]) => row(ROLE_WORDS[k] || k, v, 'mono')) : [row('Model', model, 'mono')]),
        h('div', { class: 'drow' }, h('dt', null, 'Working folder'), h('dd', null, h('span', { class: 'mono wrap' }, folder || '—'),
          folder ? button('Show in Explorer', () => post('/api/reveal', { path: folder }).catch((e) => toast(e.message, 'error')), { kind: 'link' }) : null)),
        row('Tool sets', (start.toolsets || s.toolsets || cfg.toolsets || []).join(', ') || '—'),
        ticks.length ? row('For this task', ticks.join(', ')) : null,
        row('Task id', s.id || id, 'mono small')),
      h('div', { class: 'raw-actions' }, button('Open trace', () => openTrace(id), { kind: 'quiet small', icon: 'branch' }))),
    h('h3', { class: 'det-h' }, 'Usage'));
  clear(body, summary, h('div', { class: 'tech-grid' },
    h('section', { class: 'tech-sec' }, h('h3', { class: 'tech-h' }, 'Totals'),
      h('div', { class: 'figs' },
        fig('Tokens', tokens ? count(tokens) : '—'), fig('Reasoning', t.reasoning ? count(t.reasoning) : '—'),
        fig('Cached', t.cache != null ? pct(t.cache) : '—'), fig('Cost', (t.turns ? t.cost : s.cost) != null ? money(t.turns ? t.cost : s.cost) : '—'),
        fig('Time', duration(secs) || '—'), fig('Steps', String((t.turns ? t.steps : s.steps) ?? '—')))),
    ends.length ? h('section', { class: 'tech-sec wide' }, h('h3', { class: 'tech-h' }, 'Per turn'),
      h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' },
        h('thead', null, h('tr', null, ['Turn', 'Ended', 'Check', 'Steps', 'Time', 'Tokens', 'Reasoning', 'Cached', 'Cost'].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', null, ends.map((e, i) => {
          const u = e.usage || {};
          return h('tr', null, h('td', null, String(i + 1)), h('td', null, STATUS[e.status] || e.status), h('td', null, e.verified ? String(e.verified).split('\n')[0] : 'none'),
            h('td', null, String(e.steps ?? '—')), h('td', null, duration(e.seconds) || '—'), h('td', null, count((u.prompt || 0) + (u.completion || 0)) || '—'),
            h('td', null, u.reasoning != null ? count(u.reasoning) : '—'), h('td', null, u.cache_hit != null ? pct(u.cache_hit) : '—'), h('td', null, u.cost != null ? money(u.cost) : '—'));
        }))))) : null,
    h('section', { class: 'tech-sec' }, h('h3', { class: 'tech-h' }, 'Budget used'),
      meter('Steps', s.steps || 0, lim.steps, (v) => String(v)),
      meter('Time', secs || 0, lim.seconds, (v) => duration(v)),
      meter('Tokens', tokens, lim.tokens, count))));
}
const ROLE_WORDS = { driver: 'Main model', strong: 'For hard steps', helper: 'Sub-agents', checker: 'Checks the result', vision: 'Reads the screen' };

const fig = (k, v) => h('div', { class: 'tfig' }, h('span', { class: 'tfig-v num' }, v), h('span', { class: 'tfig-k' }, k));

function meter(label, value, max, fmt) {
  const p = max ? Math.min(100, (value / max) * 100) : 0;
  return h('div', { class: 'meter' },
    h('div', { class: 'meter-text' }, h('span', null, label), h('span', { class: 'muted num' }, max ? `${fmt(value)} of ${fmt(max)}` : fmt(value))),
    h('div', { class: `meter-bar${p > 85 ? ' high' : ''}`, role: 'progressbar', 'aria-label': label, 'aria-valuemin': '0', 'aria-valuemax': String(max || 0), 'aria-valuenow': String(Math.round(value)) },
      h('span', { style: `width:${p.toFixed(1)}%` })));
}

