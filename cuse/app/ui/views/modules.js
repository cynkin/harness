// The workspace modules (docs/designs/app-v4.md, section 6; the target is dev/reference.html):
// Cost and context, Changes, Background and Log. Each draws into the body ui/panes.js gives it and
// reads only what the server already serves: /context and /drop, /changes and /undo, /tasks and
// their cancel and message, /processes and their stop, a command's /calls/{id}/stop, and the run's
// events. Rows are one line each; the row's action (Drop, Undo, Stop) shows on hover or focus.
import { h, clear, button, money, basename, clockTime, duration, toMs, isLive, clip, STATUS, shortModel } from '../dom.js';
import { icon } from '../icons.js';
import { state, run as runOf, touch } from '../store.js';
import { get, post, put, enc } from '../api.js';
import { summarize, noteText, runsCommand } from '../summary.js';
import { toast, openTrace } from '../app.js';
import { sheet, confirmSheet, openPreview } from './sheets.js';
import { refreshContext, totals, pct, skeleton, errorBox, termBlock, block } from './run.js';
import { detailsParts } from './technical.js';
import { drawFiles } from './files.js';

const sessionOf = (sid) => state.sessions.find((s) => s.id === sid) || null;

/** 12.4k, 128k, 1.2M: tokens the way the reference writes them. */
export function k(n) {
  if (n == null) return '';
  const t = (v, w) => `${(v).toFixed(v >= 100 ? 0 : 1).replace(/\.0$/, '')}${w}`;
  return n >= 1e6 ? t(n / 1e6, 'M') : n >= 1e3 ? t(n / 1e3, 'k') : String(Math.round(n));
}

/** 9s, 2m 10s, 1h 4m: an elapsed time in a row. */
function since(ms) {
  const s = Math.max(0, Math.round((Date.now() - ms) / 1000));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

// A row's action: a small bordered button that takes the value's place on hover or focus.
const act = (text, label, fn) => h('button', { class: 'mod-act', type: 'button', 'aria-label': label, title: label, onclick: (ev) => { ev.stopPropagation(); fn(ev.currentTarget); } }, text);

// ============================================================================ Cost and context

const KIND_NAMES = { system: 'System prompt', tools: 'Tool list', person: 'Your messages', reminders: 'Reminders',
  assistant: 'Replies', tool_results: 'Tool results', summaries: 'Summaries' };

/** Cost and context: used / limit, the context by category in the grey ramp, the cache and the cost, the largest results. */
export function drawCost(sid, body) {
  const r = runOf(sid), c = r.ctxData;
  if (!c) {
    if (r.ctxError) { clear(body, errorBox(`The context could not be loaded. ${r.ctxError}`, () => { r.ctxError = ''; refreshContext(sid); })); return; }
    if (!r.ctxLoading) refreshContext(sid);
    if (!body.firstChild) clear(body, skeleton(3));
    return;
  }
  const by = c.by_kind || {};
  const parts = Object.entries(by).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]);
  const total = parts.reduce((a, [, v]) => a + v, 0);
  const used = c.used ?? total, limit = c.limit || 0;
  const share = limit ? Math.round((used / limit) * 100) : null;
  const top = h('div', { class: 'mc-top' },
    h('span', { class: 'mc-big' }, k(used), limit ? h('span', { class: 'mc-of' }, ` of ${k(limit)}`) : null),
    share != null ? h('span', { class: 'mc-pct', title: `${used.toLocaleString()} of ${limit.toLocaleString()} tokens` }, `${share}% full`) : null);
  // Largest first: the strongest grey goes to the biggest share, so the bar and the legend read in one order.
  const rank = (i) => `r${Math.min(6, i + 1)}`;
  // The bar fills against the context size, so the threshold mark (compaction-next.md 1) means something.
  const scale = limit && total <= limit ? limit : total || 1;
  const bar = h('div', { class: 'mc-bar', role: 'img', 'aria-label': parts.length ? `The context by kind: ${parts.map(([kk, v]) => `${KIND_NAMES[kk] || kk} ${k(v)}`).join(', ')}` : 'The context is empty' },
    parts.map(([, v], i) => h('i', { class: rank(i), style: `width:${((v / scale) * 100).toFixed(2)}%` })));
  const at = c.compact_at;
  const meter = h('div', { class: 'mc-meter' }, bar,
    at && limit ? h('span', { class: 'mc-mark', style: `left:${at}%`, 'aria-hidden': 'true' }) : null);
  const atRow = at ? compactAtRow(sid, at, c.threshold) : null;
  if (!total) {
    clear(body, h('div', { class: 'mc' }, top, meter, atRow, h('p', { class: 'mod-empty' }, 'The context fills as the run reads and writes.')));
    return;
  }
  const legend = h('div', { class: 'mc-legend' }, parts.map(([kk, v], i) => [
    h('span', { class: `mc-sw ${rank(i)}`, 'aria-hidden': 'true' }), h('span', null, KIND_NAMES[kk] || kk), h('span', { class: 'mc-val' }, k(v))]));
  const hit = c.cache_hit_session ?? c.cache_hit_turn ?? c.cached_last_call;
  const n = c.compactions?.count || 0;
  // The figures may be older than the last reply: that there was one is read from the run itself.
  const replied = r.events.some((e) => e.type === 'assistant');
  const cacheLine = [hit != null ? `${pct(hit)} from cache` : replied ? '' : 'No reply yet',
    n ? `compacted ${n === 1 ? 'once' : n === 2 ? 'twice' : `${n} times`}` : ''].filter(Boolean).join(' · ');
  const s = sessionOf(sid), t = totals(r);
  const live = isLive(r.status || s?.status);
  const cost = (live && c.spent) || (s?.cost ?? (t.turns ? t.cost : null));
  const largest = (c.largest || []).filter((x) => x.tokens > 0).slice(0, 3);
  const results = largest.map((x) => {
    const e = r.events.find((ev) => ev.seq === x.seq);
    const what = e ? summarize(e.name, e.args, '', e.data).text : x.tool || 'result';
    return h('div', { class: 'mod-row mc-res', title: `Step ${x.step}: ${x.tool || 'result'}, ${x.tokens.toLocaleString()} tokens` },
      h('span', { class: 'mod-name' }, what),
      h('span', { class: 'mod-val' }, k(x.tokens)),
      act('Drop from context', `Drop step ${x.step}'s result from the context`, (btn) => dropResult(sid, x, btn)));
  });
  // Side chats and /compact count toward the spend limit (compaction-next.md 2).
  const side = c.side_costs || {};
  const sideLine = side.aside || side.compact
    ? h('div', { class: 'mc-sub mc-side', title: side.pending ? `${money(side.pending)} of it counts in the next run` : 'Counted in the run spend' },
      h('span', null, [side.aside ? `Side chats ${money(side.aside)}` : '', side.compact ? `/compact ${money(side.compact)}` : ''].filter(Boolean).join(' · ')),
      side.pending ? h('span', null, 'next run') : null)
    : null;
  const pins = (c.pins || []).map((p) => h('div', { class: 'mod-row has-act mc-res', title: `${p.tokens.toLocaleString()} tokens, kept word for word` },
    h('span', { class: 'mod-name' }, p.preview || 'A pinned message'),
    h('span', { class: 'mod-val' }, k(p.tokens)),
    act('Unpin', 'Unpin: a later compaction may fold it', (btn) => unpin(sid, p, btn))));
  clear(body, h('div', { class: 'mc' }, top, meter, atRow, legend,
    h('div', { class: 'mc-sub mc-tot' }, h('span', { title: cacheLine }, live ? 'Spent so far' : 'Spent in all'), h('span', { class: 'mc-sum' }, cost != null ? money(cost) : 'nothing yet')),
    h('p', { class: 'mc-cache' }, cacheLine),
    sideLine,
    // Compact now and Run details live in Ctrl+K (and /context, /usage in the composer).
    pins.length ? [h('p', { class: 'mc-sub mc-h' }, 'Pinned'), h('div', { class: 'mod-list' }, pins)] : null,
    results.length ? [h('p', { class: 'mc-sub mc-h' }, 'Largest results'), h('div', { class: 'mod-list' }, results)] : null));
}

let atEditing = null, atDraft = null;   // the session whose threshold is being typed, and what is typed: a redraw keeps both
/** "Compacts at 80% · 205k": the value edits in place and saves with PUT /api/limits, as Settings does. */
function compactAtRow(sid, at, threshold) {
  const row = h('div', { class: 'mc-at' });
  // The row swaps itself between the value and the field, so it works in the docked module and in /context alike.
  const show = (v) => {
    at = v;
    const mark = row.parentElement?.querySelector('.mc-mark');
    if (mark) mark.style.left = `${v}%`;          // the tick follows a saved value at once
    const value = h('button', { class: 'mod-link mc-at-val', type: 'button', title: 'Change when chats compact (50 to 95%)',
      'aria-label': `Compacts at ${v} percent of the context. Change` }, `${v}%`);
    value.addEventListener('click', () => { atEditing = sid; clear(row, ...editor()); });
    clear(row, h('span', null, 'Compacts at'), value, h('span', { class: 'mc-at-tok' }, threshold ? ` · ${k(Math.round((threshold / first) * v))}` : ''));
  };
  const first = at;
  const editor = () => editAt(sid, at, show);
  if (atEditing === sid) clear(row, ...editor()); else show(at);
  return row;
}

function editAt(sid, at, show) {
  const input = h('input', { class: 'input mc-at-input', type: 'number', min: '50', max: '95', step: '1', value: String(atDraft ?? at), 'aria-label': 'Compact at, percent of the context' });
  input.addEventListener('input', () => { atDraft = input.value; });
  const err = h('span', { class: 'error-text mc-at-err', role: 'alert' });
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const n = Number(input.value);
    let now = at;
    if (save && n !== at) {
      if (!Number.isInteger(n) || n < 50 || n > 95) { done = false; err.textContent = 'From 50 to 95.'; input.focus(); return; }
      try { await put('/api/limits', { 'context.compact_at_pct': n }); now = n; toast(`Chats now compact at ${n}% of the context.`); }
      catch (e) { toast(e.message, 'error'); }
    }
    atEditing = null; atDraft = null;
    show(now);
    await refreshContext(sid);
  };
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); finish(true); }
    else if (ev.key === 'Escape') { ev.preventDefault(); finish(false); }
  });
  input.addEventListener('blur', () => { if (input.isConnected) finish(true); });
  queueMicrotask(() => { input.focus(); input.select(); });
  return [h('span', null, 'Compacts at'), input, h('span', { class: 'mc-at-tok' }, '%'), err];
}

async function unpin(sid, p, btn) {
  btn.disabled = true;
  try {
    await post(`/api/sessions/${enc(sid)}/unpin`, { seq: p.seq });
    toast('Unpinned: a later compaction may fold it into the summary.');
  } catch (e) { toast(e.message, 'error'); btn.disabled = false; }
  await refreshContext(sid);
}

async function dropResult(sid, x, btn) {
  btn.disabled = true;
  try {
    const res = await post(`/api/sessions/${enc(sid)}/drop`, { seq: x.seq });
    toast(`Dropped step ${x.step}'s result: ${k(res.before)} to ${k(res.after)} tokens.`);
  } catch (e) { toast(e.message, 'error'); btn.disabled = false; }
  await refreshContext(sid);
}

let keepText = '';
/** Compact now (it was in Technical's Context): what to keep, what it costs, the button. */
export function openCompact(sid) {
  const c = runOf(sid).ctxData || {};
  const keep = h('input', { class: 'input', type: 'text', value: keepText, placeholder: 'What to keep word for word (optional)', 'aria-label': 'What the summary should keep' });
  keep.addEventListener('input', () => { keepText = keep.value; });
  const usd = c.compact_cost?.usd;
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const go = button('Compact now', async () => {
    go.disabled = true;
    try {
      const res = await post(`/api/sessions/${enc(sid)}/compact`, { keep: keep.value.trim() });
      toast(res.queued ? 'Queued: the run compacts at its next step.'
        : [res.pinned ? `Pinned ${res.pinned} message${res.pinned === 1 ? '' : 's'}.` : '',
          res.stage ? `Compacted: ${k(res.before)} to ${k(res.after)} tokens.` : `Nothing to compact (${k(res.before)} tokens).`,
          res.pins_left ? `${res.pins_left} more not pinned: pins may take at most half the ${k(res.threshold)} threshold.` : '',
          res.pins_over ? `Pinned messages alone are ${k(res.pins_over)}, over the ${k(res.threshold)} threshold; the rest was compacted.` : ''].filter(Boolean).join(' '));
      s.close();
      refreshContext(sid);
    } catch (e) { err.textContent = e.message; err.hidden = false; go.disabled = false; }
  }, { kind: 'primary' });
  const s = sheet({
    title: 'Compact the context',
    body: h('div', { class: 'sheet-body' },
      h('p', { class: 'muted small' }, 'Older steps are summarised so the run has room again. The messages your words name are pinned and kept word for word. '
        + (usd ? `The next request costs about ${money(usd)} more because the cache restarts.` : 'The cache restarts after a compaction.')),
      keep, err, h('div', { class: 'sheet-foot' }, h('span', { class: 'spacer' }), button('Cancel', () => s.close(), { kind: 'quiet' }), go)),
  });
}

/** Run details (they were the Details panel): the task, its setup, usage per turn and the budget used. */
export function openDetails(sid) {
  sheet({ title: 'Run details', wide: true, cls: 'mod-sheet', body: h('div', { class: 'sheet-body' }, detailsParts(sid).usage) });
}

/** The run's files and outputs as the Files panel showed them (Preview, Show folder, each change), from Ctrl+K. */
export function openFiles(sid) {
  const body = h('div', { class: 'sheet-body' });
  sheet({ title: 'Files of this run', wide: true, cls: 'mod-sheet', body });
  drawFiles(sid, body);
}

// ============================================================================ Changes

const WRITES = ['write_file', 'edit_file', 'download'];
const norm = (p) => String(p).replace(/\//g, '\\').toLowerCase();
const linesOf = (s) => { const t = String(s ?? ''); return t ? t.replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n') : []; };

/** A line diff of a and b: [{t: ' ' | '-' | '+', s}]. Long texts fall back to all removed, all added. */
export function lineDiff(a, b) {
  const x = linesOf(a), y = linesOf(b);
  if (x.length * y.length > 250000) return [...x.map((s) => ({ t: '-', s })), ...y.map((s) => ({ t: '+', s }))];
  const m = x.length, n = y.length;
  const L = Array.from({ length: m + 1 }, () => new Uint32Array(n + 1));
  for (let i = m - 1; i >= 0; i--) for (let j = n - 1; j >= 0; j--) L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = [];
  let i = 0, j = 0;
  while (i < m && j < n) {
    if (x[i] === y[j]) { out.push({ t: ' ', s: x[i] }); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) out.push({ t: '-', s: x[i++] });
    else out.push({ t: '+', s: y[j++] });
  }
  while (i < m) out.push({ t: '-', s: x[i++] });
  while (j < n) out.push({ t: '+', s: y[j++] });
  return out;
}

/** The pieces of text one file tool event changed: [{old, new}] for an edit, a new file's content, or null when unknown. */
function hunksOf(e) {
  if (e.name === 'edit_file') {
    const a = e.args || {};
    const list = [...(a.old ? [{ old: a.old, new: a.new || '' }] : []), ...(Array.isArray(a.edits) ? a.edits : []).map((x) => ({ old: x?.old || '', new: x?.new || '' }))];
    return list.filter((x) => x.old || x.new);
  }
  if (e.name === 'write_file' && e.data?.replaced === false) return [{ old: '', new: e.args?.content || '' }];
  return null;
}

/** Each file the run wrote or changed, in the order it first touched them, with how much changed and its undo records. */
export function fileRows(r) {
  const rows = new Map();
  const row = (p) => {
    const key = norm(p);
    if (!rows.has(key)) rows.set(key, { path: p, name: basename(p), events: [], changes: [] });
    return rows.get(key);
  };
  for (const e of r.events) {
    if (e.type !== 'tool' || e.ok === false || e.changed === false) continue;
    if (!(e.changed === true || WRITES.includes(e.name))) continue;
    const p = e.data?.path || e.args?.destination || e.args?.dest || e.args?.path;
    if (typeof p === 'string' && p) row(p).events.push(e);
  }
  for (const c of r.changes || []) for (const p of c.paths || []) row(p).changes.push(c);
  for (const f of rows.values()) {
    const first = f.events[0];
    // New: its first write made it (the server says so), or it has no backup because nothing was there.
    f.isNew = !!first && (first.data?.replaced === false || (['write_file', 'download'].includes(first.name) && first.data?.replaced == null && !f.changes.length));
    f.plus = 0; f.minus = 0; f.known = f.events.length > 0;
    for (const e of f.events) {
      const hs = hunksOf(e);
      if (!hs) { f.known = false; continue; }
      for (const x of hs) for (const d of lineDiff(x.old, x.new)) { if (d.t === '+') f.plus++; else if (d.t === '-') f.minus++; }
    }
    f.open = f.changes.filter((c) => !c.undone).map((c) => c.n).sort((a, b) => b - a);
    // A new file whose later edits were put back is still the run's new file, not an undone one.
    f.undone = !f.isNew && f.changes.length > 0 && !f.open.length;
    f.value = f.undone ? 'undone' : f.isNew ? 'new' : f.known ? `+${f.plus} −${f.minus}` : 'changed';
  }
  return [...rows.values()];
}

/** Loads the change records once; Changes redraws when they arrive. */
function loadChanges(sid, again) {
  const r = runOf(sid);
  if (r.changes != null || r.changesLoading) return;
  r.changesLoading = true;
  get(`/api/sessions/${enc(sid)}/changes`).then((v) => { r.changes = v; r.changesError = ''; }, (e) => { r.changes = []; r.changesError = e.message; })
    .finally(() => { r.changesLoading = false; again(); });
}

export const changesCount = (sid) => (sid ? fileRows(runOf(sid)).filter((f) => !f.undone).length : 0);
export const changesEmpty = (sid) => !!sid && runOf(sid).changes != null && !fileRows(runOf(sid)).length;

async function undoNumbers(sid, ns) {
  const restored = new Set();
  for (const n of ns) {
    const res = await post(`/api/sessions/${enc(sid)}/undo`, { n });
    for (const p of res?.restored || []) restored.add(p);
  }
  return [...restored];
}

const undoHeads = new Map();        // sid -> its Undo all button, kept so the header is redrawn in place
/** Changes' header action: Undo all, while some change can be put back. */
export function changesTools(sid, redraw) {
  if (!sid) return null;
  const open = [...new Set(fileRows(runOf(sid)).flatMap((f) => f.open))].sort((a, b) => b - a);
  if (!open.length) return null;
  let b = undoHeads.get(sid);
  if (!b) {
    b = h('button', { class: 'mod-head-act', type: 'button', title: 'Put back every file this run changed' }, 'Undo all');
    undoHeads.set(sid, b);
  }
  b.onclick = () => {
    const rows = fileRows(runOf(sid)).filter((f) => f.open.length);
    const now = [...new Set(rows.flatMap((f) => f.open))].sort((x, y) => y - x);
    confirmSheet({
      title: `Put back ${rows.length === 1 ? rows[0].name : `${rows.length} files`}?`,
      lines: ['Each file goes back to how it was before this run changed it. Files the run created stay where they are.', rows.map((f) => f.name).join(', ')],
      confirm: 'Undo all',
      onConfirm: async () => {
        const got = await undoNumbers(sid, now);
        toast(got.length ? `Put back ${got.length === 1 ? basename(got[0]) : `${got.length} files`}.` : 'Nothing needed putting back.');
        afterUndo(sid, redraw);
      },
    });
  };
  return b;
}

function afterUndo(sid, redraw) {
  const r = runOf(sid);
  r.changes = null; r.artifacts = null;
  touch('undone');
  loadChanges(sid, redraw);
}

/** Changes: each file the run wrote or changed, its name then `new` or `+12 −3`; Undo on hover; a click opens the diff. */
export function drawChanges(sid, body, redraw) {
  const r = runOf(sid);
  if (r.changes == null) { loadChanges(sid, redraw); if (!body.firstChild) clear(body, skeleton(1)); return; }
  const rows = fileRows(r);
  const err = r.changesError ? errorBox(`The undo records could not be loaded. ${r.changesError}`, () => afterUndo(sid, redraw)) : null;
  clear(body, err, h('div', { class: 'mod-list', role: 'list', 'aria-label': 'Files this run changed' }, rows.map((f) => {
    const undo = f.open.length ? act('Undo', `Undo the changes to ${f.name}`, async (btn) => {
      btn.disabled = true;
      try {
        const got = await undoNumbers(sid, f.open);
        toast(got.length ? `Put back ${f.name}${got.length > 1 ? ` and ${got.length - 1} other file${got.length > 2 ? 's' : ''} changed with it` : ''}.` : 'Nothing needed putting back.');
      } catch (e) { toast(e.message, 'error'); btn.disabled = false; }
      afterUndo(sid, redraw);
    }) : null;
    const tip = `${f.path}\n${f.undone ? 'Put back' : f.isNew ? 'Made by this run' : f.known ? `${f.plus} lines added, ${f.minus} removed` : 'Changed by this run'}`
      + (f.open.length ? '' : f.isNew && !f.undone ? '\nA new file has no copy to go back to.' : '');
    return h('div', { class: `mod-row ch-row${f.undone ? ' gone' : ''}${undo ? ' has-act' : ''}`, role: 'listitem', tabindex: '0', title: tip,
      onclick: () => openDiff(sid, f, redraw), onkeydown: (ev) => { if (ev.key === 'Enter' && ev.target === ev.currentTarget) openDiff(sid, f, redraw); } },
    h('span', { class: 'mod-name' }, f.name), h('span', { class: 'mod-val' }, f.value), undo);
  })));
}

/** The diff of one file in a sheet: each edit as a hunk, a new file as its lines; Preview, Show folder and Undo below. */
function openDiff(sid, f, redraw) {
  const hunks = [];
  let opaque = 0;
  for (const e of f.events) {
    const hs = hunksOf(e);
    if (!hs) { opaque++; continue; }
    for (const x of hs) hunks.push({ e, ops: lineDiff(x.old, x.new) });
  }
  const view = hunks.map(({ e, ops }) => h('section', { class: 'df-hunk' },
    h('p', { class: 'df-at' }, `${e.name} · ${clockTime(e.t)}`),
    h('pre', { class: 'df-code' }, ops.map((d) => h('span', { class: `df-l${d.t === '+' ? ' add' : d.t === '-' ? ' del' : ''}` }, `${d.t} ${d.s}`)))));
  const cmds = f.changes.filter((c) => !['write_file', 'edit_file'].includes(c.tool));
  const unknown = opaque || (!f.events.length && f.changes.length) || cmds.length
    ? h('p', { class: 'muted small' }, f.events.length ? 'Some of these changes replaced the whole file or came from a command; their lines are not kept, so only the edits above show. Preview shows the file as it is now.'
      : 'A command changed this file. Its lines before and after are not kept, so there is no diff; Undo puts back the copy taken before the command.') : null;
  // Where the edits' own lines are missing, the copy kept before the first change shows the whole
  // difference instead (GET /api/sessions/{sid}/diff; part-rows.md, the in-app diff).
  const whole = unknown && !f.isNew ? h('div', { class: 'df-whole' }, skeleton(2)) : null;
  if (whole) {
    get(`/api/sessions/${enc(sid)}/diff?path=${encodeURIComponent(f.path)}`).then((d) => {
      if (d.binary) return clear(whole, h('p', { class: 'muted small' }, 'This file is binary or too big to show as lines (Settings › Limits › files.diff_bytes).'));
      if (d.same) return clear(whole, h('p', { class: 'muted small' }, 'The file is the same as before this task changed it.'));
      unknown.hidden = true;
      clear(whole, h('section', { class: 'df-hunk' },
        h('p', { class: 'df-at' }, `Since change ${d.from}, the whole file${d.gone ? ' (now deleted)' : ''}`),
        h('pre', { class: 'df-code' }, d.lines.map((l) => h('span', { class: `df-l${l[0] === '+' ? ' add' : l[0] === '-' ? ' del' : l.startsWith('@@') ? ' at' : ''}` }, l)))));
    }, () => clear(whole));
  }
  const s = sheet({
    title: f.name, wide: true, cls: 'mod-sheet df-sheet',
    body: h('div', { class: 'sheet-body' },
      h('p', { class: 'small muted mono wrap' }, f.path),
      h('p', { class: 'df-sum' }, f.isNew ? 'New file' : f.undone ? 'Put back' : f.known ? `${f.plus} added, ${f.minus} removed` : 'Changed'),
      view.length ? view : null, whole, unknown,
      h('div', { class: 'sheet-foot' },
        button('Preview', () => openPreview(sid, f.path), { kind: 'quiet', icon: 'eye' }),
        button('Show in folder', () => post('/api/reveal', { path: f.path.replace(/[\\/][^\\/]*$/, '') }).catch((e) => toast(e.message, 'error')), { kind: 'quiet', icon: 'folder' }),
        h('span', { class: 'spacer' }),
        f.open.length ? button('Undo', async (ev) => {
          ev.currentTarget.disabled = true;
          try { await undoNumbers(sid, f.open); toast(`Put back ${f.name}.`); s.close(); } catch (e) { toast(e.message, 'error'); }
          afterUndo(sid, redraw);
        }, { kind: 'quiet', icon: 'undo' }) : null,
        button('Close', () => s.close(), { kind: 'primary', autofocus: true }))),
  });
}

// ============================================================================ Background

const procs = { rows: null, error: '', busy: false, at: 0 };
/** GET /api/processes, at most every 2 s; Background redraws when it answers. */
function loadProcs(again, force = false) {
  if (procs.busy || (!force && Date.now() - procs.at < 2000)) return;
  procs.busy = true;
  get('/api/processes').then((v) => { procs.rows = v; procs.error = ''; }, (e) => { procs.rows = procs.rows || []; procs.error = e.status === 404 ? '' : e.message; })
    .finally(() => { procs.busy = false; procs.at = Date.now(); again(); });
}

/** Asks for the processes again (at most every 2 s) while Background shows, even in its empty state. */
export const pollProcs = (again) => loadProcs(again);

// A sub-agent's session id begins with when it started (YYYYMMDD-HHMMSS).
function startOfId(id) {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/.exec(String(id || ''));
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]).getTime() : null;
}
const TASK_DOT = { running: 'run', waiting: 'needs', blocked: 'needs', queued: 'paused', failed: 'bad' };
const LIVE_TASK = ['queued', 'running', 'waiting', 'blocked'];

/** Everything the main agent started that the conversation does not show: sub-agents, background commands, processes. */
export function bgRows(sid) {
  const r = runOf(sid);
  const out = [];
  for (const t of r.tasks || []) {
    const live = LIVE_TASK.includes(t.state);
    const t0 = startOfId(t.session_id || basename(t.session || ''));
    out.push({
      key: `task:${t.id}`, kind: 'task', task: t, live, dot: TASK_DOT[t.state] || '',
      name: `${t.agent || 'sub-agent'}: ${t.title || `task ${t.id}`}`,
      value: live ? (t.state === 'waiting' ? 'waiting for you' : t.state === 'queued' ? 'queued' : t0 ? since(t0) : `${t.steps || 0} steps`) : t.state,
      stop: live ? () => post(`/api/sessions/${enc(sid)}/tasks/${enc(t.id)}/cancel`).then(() => 'Cancelling the sub-agent.') : null,
      stopWord: 'Stop', tip: `Sub-agent ${t.id} · ${t.state}${t.steps != null ? ` · ${t.steps} steps` : ''}`,
    });
  }
  const shellCmds = new Set();
  for (const [call, sh] of r.shells) {
    if (!sh.background) continue;
    shellCmds.add(sh.command);
    out.push({
      key: `shell:${call}`, kind: 'shell', live: !sh.done, dot: sh.done ? (sh.code && !sh.stopped ? 'bad' : '') : 'run',
      name: sh.command || 'command', value: sh.done ? (sh.stopped ? 'stopped' : sh.code != null ? `exit ${sh.code}` : 'ended') : since(sh.started),
      stop: sh.done ? null : () => post(`/api/sessions/${enc(sid)}/calls/${enc(call)}/stop`).then(() => 'Stopping the command.'),
      stopWord: 'Stop', tip: `A command running in the background${sh.started ? `, started ${clockTime(sh.started)}` : ''}`,
    });
  }
  for (const p of procs.rows || []) {
    if (p.session !== sid || shellCmds.has(p.command)) continue;
    const live = p.state === 'running';
    out.push({
      key: `proc:${p.pid}`, kind: 'proc', live, dot: live ? 'run' : '',
      name: p.command || `pid ${p.pid}`, value: live ? (p.started ? since(p.started * 1000) : 'running') : p.state || 'ended',
      stop: live ? () => post(`/api/processes/${enc(p.pid)}/stop`).then((res) => { if (!res.stopped) throw new Error(res.message || 'Not stopped.'); return res.message || 'Stopped.'; }) : null,
      stopWord: 'Stop', tip: `pid ${p.pid}${p.started ? ` · started ${clockTime(p.started * 1000)}` : ''}`,
    });
  }
  const live = out.filter((x) => x.live), ended = out.filter((x) => !x.live);
  return [...live, ...ended.slice(0, 12)];
}

export const bgCount = (sid) => (sid ? bgRows(sid).filter((x) => x.live).length : 0);
export const bgEmpty = (sid) => !!sid && Array.isArray(runOf(sid).tasks) && procs.rows != null && !bgRows(sid).length;

const openTasks = new Set();      // sid:task id of sub-agents whose detail is open

/** Background: a status dot, the name in mono, the elapsed time; Stop on hover. A sub-agent opens to its result and Message. */
export function drawBackground(sid, body, redraw) {
  loadProcs(redraw);
  const r = runOf(sid);
  if (!Array.isArray(r.tasks) || procs.rows == null) { if (!body.firstChild) clear(body, skeleton(1)); return; }
  const rows = bgRows(sid);
  // A message being typed to a sub-agent is never wiped by the next tick.
  if (body.contains(document.activeElement) && document.activeElement.classList.contains('board-msg')) return;
  const sig = rows.map((x) => `${x.key}|${x.dot}|${x.live}|${openTasks.has(`${sid}:${x.key}`)}`).join(',');
  const list = body.querySelector(':scope > .bg-list');
  // The same rows as last time: only the times change, in place, so hover and focus stay put.
  if (list && list.dataset.sig === sig) {
    for (const x of rows) { const v = list.querySelector(`[data-key="${CSS.escape(x.key)}"] .mod-val`); if (v && v.textContent !== x.value) v.textContent = x.value; }
    return;
  }
  const none = !rows.some((x) => x.live);
  clear(body,
    procs.error ? h('p', { class: 'mod-note' }, `The processes could not be loaded. ${procs.error}`) : null,
    none ? h('p', { class: 'mod-empty' }, 'Nothing running in the background.') : null,
    h('div', { class: 'mod-list bg-list', role: 'list', 'aria-label': 'Background work', dataset: { sig } }, rows.map((x) => {
      const okey = `${sid}:${x.key}`;
      const stop = x.stop ? act(x.stopWord, `Stop ${x.name}`, async (btn) => {
        btn.disabled = true;
        try { toast(await x.stop()); } catch (e) { toast(e.message, 'error'); btn.disabled = false; }
        if (x.kind === 'task') { r.tasks = null; reloadTasks(sid, redraw); }
        loadProcs(redraw, true);
      }) : null;
      const line = h('div', { class: `mod-row bg-row${x.live ? '' : ' gone'}${stop ? ' has-act' : ''}`, role: 'listitem', title: `${x.name}\n${x.tip}`, dataset: { key: x.key },
        tabindex: x.kind === 'task' ? '0' : null, 'aria-expanded': x.kind === 'task' ? String(openTasks.has(okey)) : null,
        onclick: x.kind === 'task' ? () => { if (openTasks.has(okey)) openTasks.delete(okey); else openTasks.add(okey); redraw(); } : null,
        onkeydown: x.kind === 'task' ? (ev) => { if (ev.key === 'Enter' && ev.target === ev.currentTarget) ev.currentTarget.click(); } : null },
      h('span', { class: `fdot ${x.dot}`, 'aria-label': x.live ? 'running' : 'ended', role: 'img' }), h('span', { class: 'mod-name' }, x.name), h('span', { class: 'mod-val' }, x.value), stop);
      return x.kind === 'task' && openTasks.has(okey) ? [line, taskDetail(sid, x.task, x.live)] : line;
    })));
}

function reloadTasks(sid, again) {
  const r = runOf(sid);
  get(`/api/sessions/${enc(sid)}/tasks`).then((v) => { r.tasks = v; }, () => { r.tasks = []; }).finally(again);
}

// A sub-agent opened: its last result line, the files it may write, and Message (the person's own note to it).
function taskDetail(sid, t, live) {
  const result = String(t.result || '').trim().split('\n').filter(Boolean).pop() || '';
  const claims = Array.isArray(t.claims) ? t.claims : t.claims ? [String(t.claims)] : [];
  const field = h('input', { class: 'input board-msg', type: 'text', placeholder: 'Message to this sub-agent', 'aria-label': `Message to ${t.title || 'the sub-agent'}` });
  field.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter' || !field.value.trim()) return;
    post(`/api/sessions/${enc(sid)}/tasks/${enc(t.id)}/message`, { text: field.value.trim() }).then(() => { field.value = ''; toast('Message sent to the sub-agent.'); }, (e) => toast(e.message, 'error'));
  });
  return h('div', { class: 'bg-detail' },
    h('p', null, result || (live ? 'No result yet.' : 'It ended without a result.')),
    claims.length ? h('p', { class: 'mono small muted', title: claims.join('\n') }, `May write ${claims.join(', ')}`) : null,
    live ? field : null);
}

/** Every process cuse started, across tasks (the old Processes panel), from Ctrl+K. */
export function openProcesses() {
  const body = h('div', { class: 'sheet-body' }, skeleton(3));
  sheet({ title: 'Processes cuse started', wide: true, cls: 'mod-sheet', body });
  const draw = async () => {
    let rows;
    try { rows = await get('/api/processes'); } catch (e) { clear(body, errorBox(`The processes could not be loaded. ${e.message}`, draw)); return; }
    const goalOf = (sid) => state.sessions.find((s) => s.id === sid)?.goal || sid;
    clear(body, rows.length ? h('div', { class: 'mod-list', role: 'list' }, rows.map((p) => {
      const live = p.state === 'running';
      return h('div', { class: `mod-row bg-row two${live ? '' : ' gone'}${live ? ' has-act' : ''}`, role: 'listitem', title: p.command },
        h('span', { class: `fdot ${live ? 'run' : ''}`, 'aria-hidden': 'true' }),
        h('span', { class: 'mod-name' }, p.command || `pid ${p.pid}`, h('span', { class: 'mod-sub' }, `pid ${p.pid} · ${clip(goalOf(p.session), 60)}`)),
        h('span', { class: 'mod-val' }, live ? (p.started ? since(p.started * 1000) : 'running') : p.state),
        live ? act('Stop', `Stop pid ${p.pid}`, async (btn) => {
          btn.disabled = true;
          try { const res = await post(`/api/processes/${enc(p.pid)}/stop`); toast(res.message || (res.stopped ? 'Stopped.' : 'Not stopped.'), res.stopped ? '' : 'error'); }
          catch (e) { toast(e.message, 'error'); }
          draw();
        }) : null);
    })) : h('p', { class: 'mod-empty' }, 'cuse has not started any process.'));
  };
  draw();
}

// ============================================================================ Log

// The filter chips, in order, and which events each one holds.
const KINDS = [['tool', 'tool'], ['gate', 'gate'], ['assistant', 'assistant'], ['run', 'run'], ['note', 'notes']];
const kindOf = (e) => (e.type === 'tool' ? 'tool' : e.type === 'approval' ? 'gate' : e.type === 'assistant' ? 'assistant'
  : ['start', 'end', 'user', 'pause', 'checkpoint', 'change', 'artifact'].includes(e.type) ? 'run' : 'note');
const filter = { off: new Set(), text: '' };     // kept across tasks, like a terminal's filter
const PAGE = 300;

const argsLine = (a) => {
  if (!a || typeof a !== 'object') return '';
  const parts = Object.entries(a).filter(([, v]) => v !== '' && v != null && !(Array.isArray(v) && !v.length))
    .map(([kk, v]) => `${kk}: ${typeof v === 'string' ? `"${clip(v.replace(/\s+/g, ' '), 60)}"` : clip(JSON.stringify(v), 40)}`);
  return parts.length ? `{${parts.join(', ')}}` : '';
};

/** One event as one log line: [kind word, text, failed]. */
function lineOf(e) {
  if (e.type === 'tool') {
    const res = e.ok === false ? 'failed' : e.changed ? 'changed' : 'ok';
    return [e.name || 'tool', `${argsLine(e.args)} → ${res}${e.seconds >= 0.05 ? ` · ${duration(e.seconds)}` : ''}`, e.ok === false];
  }
  if (e.type === 'assistant') {
    const u = e.usage || {}, said = String(e.message?.content || '').trim().split('\n')[0];
    return ['assistant', [said ? `“${clip(said, 80)}”` : '', shortModel(e.model || ''), u.prompt != null ? `${k(u.prompt)} in, ${k(u.completion || 0)} out${u.cached ? `, ${k(u.cached)} cached` : ''}` : ''].filter(Boolean).join(' · ')];
  }
  if (e.type === 'approval') return ['gate', `${e.tool || ''} → ${e.verdict || ''}${e.answer ? ` → ${e.answer}` : ''}${e.reason ? ` (${e.reason})` : ''}`];
  if (e.type === 'start') return ['start', e.goal || ''];
  if (e.type === 'end') { const u = e.usage || {}; return ['end', [STATUS[e.status] || e.status, `check ${e.verified || 'none'}`, e.steps != null ? `${e.steps} steps` : '', duration(e.seconds), u.cost != null ? money(u.cost) : ''].filter(Boolean).join(' · '), e.status === 'error']; }
  if (e.type === 'user') return ['you', clip(String(e.request || e.content || '').replace(/\s+/g, ' '), 200)];
  if (e.type === 'change') return ['change', `${e.n ?? ''} ${e.tool || ''}: ${(e.paths || []).join(', ')}`];
  if (e.type === 'pause') return ['pause', e.on ? 'paused' : 'resumed'];
  return [e.type, noteText(e) || ''];
}

/** What a line opens to: the arguments, the result or the command's terminal, Open trace. */
function fillOf(e, sid) {
  const r = runOf(sid);
  if (e.type === 'tool') return (box) => {
    const args = e.args && Object.keys(e.args).length ? JSON.stringify(e.args, null, 2) : '';
    const content = typeof e.content === 'string' ? e.content : JSON.stringify(e.content, null, 2);
    const live = runsCommand(e.name) && e.call_id ? r.shells.get(e.call_id) : null;
    box.append(args ? block('Arguments', args) : null,
      runsCommand(e.name) ? termBlock({ sid, call: e.call_id, shell: live, e: live ? null : e }).root : block(e.ok === false ? 'Result (failed)' : 'Result', content || '(nothing returned)'),
      h('div', { class: 'raw-actions' }, button('Open trace', () => openTrace(sid, e.seq), { kind: 'quiet small', icon: 'branch' })));
  };
  if (e.type === 'assistant') { const text = String(e.message?.content || '').trim(); return text || e.message?.reasoning ? (box) => box.append(text ? block('Reply', text) : null, e.message?.reasoning ? block('Reasoning', String(e.message.reasoning)) : null) : null; }
  if (e.type === 'approval' || e.type === 'end' || e.type === 'start') return (box) => box.append(block('Event', JSON.stringify(e, null, 2)));
  const detail = e.content || e.summary || e.note || (e.stubs ? Object.values(e.stubs).join('\n') : '') || e.reason || (e.ignored || []).join('\n') || '';
  return detail ? (box) => box.append(block('Detail', String(detail))) : null;
}

const hhmmss = (t) => { const ms = toMs(t); return ms == null ? '' : new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }); };

/**
 * The Log of one run: the raw events in mono, one line each, filterable by kind (chips that show
 * their state) and by text. A line opens to its arguments and result. sync() follows new events,
 * focus(seq) opens one, stream() shows the model's live words. `place` is called when the filter
 * bar moves between the header (a wide module) and the top of the body (a narrow one).
 */
export function createLog(sid, place) {
  const r = runOf(sid);
  const list = h('div', { class: 'lg-list', role: 'list', 'aria-label': 'Events of this run' });
  const more = h('div', { class: 'lg-more' });
  const live = h('div', { class: 'lg-live' });
  const streamBox = h('div', { class: 'lg-stream', hidden: true });
  const none = h('p', { class: 'mod-empty', hidden: true }, 'No event matches the filter.');
  const chips = KINDS.map(([kk, word]) => h('button', { class: 'lg-chip', type: 'button', dataset: { kind: kk }, 'aria-pressed': String(!filter.off.has(kk)), title: `Show or hide ${word} events`,
    onclick: () => { if (filter.off.has(kk)) filter.off.delete(kk); else filter.off.add(kk); apply(); } }, word));
  const box = h('input', { class: 'lg-box', type: 'search', placeholder: 'Filter events', 'aria-label': 'Filter events by text', value: filter.text, spellcheck: 'false' });
  box.addEventListener('input', () => { filter.text = box.value; apply(); });
  box.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && box.value) { ev.stopPropagation(); box.value = ''; filter.text = ''; apply(); } });
  const bar = h('div', { class: 'lg-bar', role: 'group', 'aria-label': 'Filter the log' }, h('div', { class: 'lg-chips' }, chips), h('label', { class: 'lg-find' }, icon('search'), box));
  const top = h('div', { class: 'lg-top' });
  const root = h('div', { class: 'lg' }, top, more, list, live, streamBox, none);
  let first = Math.max(0, r.events.length - PAGE), done = first, wide = null;
  const texts = new WeakMap();

  function row(e) {
    const [word, text, bad] = lineOf(e);
    const kind = kindOf(e);
    const fill = fillOf(e, sid);
    const line = h(fill ? 'button' : 'div', { class: 'lg-line', type: fill ? 'button' : null, 'aria-expanded': fill ? 'false' : null },
      h('span', { class: 'lg-t' }, hhmmss(e.t)), h('span', { class: `lg-k${bad ? ' bad' : ''}` }, word), h('span', { class: 'lg-x' }, text));
    const el = h('div', { class: 'lg-row', role: 'listitem', dataset: { seq: e.seq, kind } }, line);
    texts.set(el, `${word} ${text}`.toLowerCase());
    if (fill) line.addEventListener('click', () => {
      const open = line.getAttribute('aria-expanded') !== 'true';
      line.setAttribute('aria-expanded', String(open));
      let body = el.querySelector(':scope > .lg-body');
      if (open && !body) { body = h('div', { class: 'lg-body' }); fill(body); el.append(body); }
      if (body) body.hidden = !open;
    });
    return el;
  }
  const visible = (el) => !filter.off.has(el.dataset.kind) && (!filter.text || texts.get(el)?.includes(filter.text.toLowerCase()));
  function apply() {
    for (const c of chips) c.setAttribute('aria-pressed', String(!filter.off.has(c.dataset.kind)));
    let shown = 0;
    for (const el of list.children) { const v = visible(el); el.hidden = !v; if (v) shown++; }
    none.hidden = !!shown || !list.children.length;
  }
  function drawMore() { clear(more, first > 0 ? h('button', { class: 'mod-link', type: 'button', onclick: () => earlier() }, `Show ${Math.min(PAGE, first)} earlier events (${first} hidden)`) : null); }
  function earlier(to = Math.max(0, first - PAGE)) {
    const frag = document.createDocumentFragment();
    for (let i = to; i < first; i++) frag.append(row(r.events[i]));
    list.prepend(frag); first = to; drawMore(); apply();
  }
  const pane = () => root.closest('.pn-pane');
  const atEnd = () => { const p = pane(); return !p || p.scrollHeight - p.scrollTop - p.clientHeight < 24; };
  // The filter bar sits in the header when the module is wide enough, else at the top of the body.
  const ro = new ResizeObserver(() => {
    const w = root.getBoundingClientRect().width;
    if (!w) return;
    const now = w >= 560;
    if (now !== wide) { wide = now; place(); }
  });
  ro.observe(root);
  drawMore();

  const handle = {
    root,
    tools: () => (wide ? bar : null),
    draw() {
      if (wide === false || wide === null) { if (bar.parentNode !== top) top.append(bar); } else if (bar.parentNode === top) top.replaceChildren();
      top.hidden = !!wide;
      handle.sync();
    },
    sync() {
      if (r.load !== 'ready') return;
      const follow = atEnd();
      const frag = document.createDocumentFragment();
      for (; done < r.events.length; done++) frag.append(row(r.events[done]));
      list.append(frag);
      // A command running with no step logged yet shows live at the end.
      const logged = new Set(r.events.filter((e) => e.type === 'tool' && e.call_id).map((e) => e.call_id));
      const want = [...r.shells].filter(([call, sh]) => !logged.has(call) && !sh.done);
      if (want.map(([c]) => c).join() !== live.dataset.calls) {
        live.dataset.calls = want.map(([c]) => c).join();
        clear(live, want.map(([call, sh]) => termBlock({ sid, call, shell: sh, flat: true }).root));
      }
      handle.stream();
      apply();
      if (follow) { const p = pane(); if (p) p.scrollTop = p.scrollHeight; }
    },
    stream() {
      const s = r.stream;
      const text = s && (s.reasoning || s.tool ? `${s.tool ? `Calling ${s.tool}\n` : ''}${s.reasoning || ''}` : '');
      streamBox.hidden = !text;
      if (text) clear(streamBox, h('span', { class: 'lg-k' }, 'model, live'), h('pre', { class: 'lg-x' }, text.slice(-1500)));
    },
    focus(seq) {
      const i = r.events.findIndex((e) => e.seq === seq);
      if (i >= 0 && i < first) earlier(i);
      const el = list.querySelector(`[data-seq="${seq}"]`);
      if (!el) return;
      if (filter.off.has(el.dataset.kind) || !visible(el)) { filter.off.delete(el.dataset.kind); filter.text = ''; box.value = ''; apply(); }
      const b = el.querySelector(':scope > button.lg-line');
      if (b && b.getAttribute('aria-expanded') !== 'true') b.click();
      el.scrollIntoView({ block: 'start' });
      el.classList.add('flash');
      b?.focus({ preventScroll: true });
    },
    destroy() { ro.disconnect(); },
  };
  return handle;
}
