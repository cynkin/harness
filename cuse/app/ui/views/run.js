// The centre: one run's header, transcript, waiting cards, and the composer.
import { h, clear, button, iconButton, duration, money, count, clockTime, clip, prose, STATUS, statusDot, isLive, toMs, copyText, liveSeconds } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, run as runOf, currentSession, touch, modeLabel, save } from '../store.js';
import { get, post, del, enc } from '../api.js';
import { summarize, noteText, ANSWER } from '../summary.js';
import { toast, openNewTask, startTask, loadRun, refreshSessions, openTrace } from '../app.js';
import { confirmSheet } from './sheets.js';
import { parseSgr, promptFor, storedOutput, stripUnsafe } from '../term.js';

const PAGE = 300;                  // rows rendered at once; earlier ones on request
const NOTES = new Set(['reminder', 'compaction', 'compaction_short', 'retry']);

let el = {};                       // the parts of the view
let shown = null;                  // the session id the transcript shows
let firstShown = 0;                // index into events of the first rendered event
let rendered = 0;                  // events consumed so far (index into events)
let atBottom = true, unseen = 0;
let seenCtx = 0;                   // events looked at for an end or a compaction (index into events)
let nextNo = 0;                    // tool steps numbered so far, up to `rendered`: the rail's numbers are real
const EFFORTS = [['', 'default'], ['off', 'off'], ['low', 'low'], ['medium', 'medium'], ['high', 'high']];

export function mountRun(main) {
  el.main = main;
  el.scroller = h('div', { class: 'scroller', onscroll: onScroll });
  el.column = h('div', { class: 'column' });
  el.scroller.append(el.column);
  el.jump = h('button', { class: 'jump', type: 'button', hidden: true, onclick: () => scrollToEnd(true) }, icon('arrowDown'), h('span', null, 'Jump to latest'));
  el.live = h('div', { class: 'sr-only', 'aria-live': 'polite', 'aria-atomic': 'true' });
  el.planLine = h('div', { class: 'plan-line', hidden: true });
  el.composer = composer();
  // The band sits above the scroller, so it stays in sight however far the run is scrolled.
  el.bandWords = h('p', { class: 'band-words' });
  el.bandLine = h('p', { class: 'band-line' });
  el.band = h('section', { class: 'band', 'aria-label': 'Whose turn', hidden: true }, h('div', { class: 'column' }, el.bandWords, el.bandLine));
  el.bottom = h('div', { class: 'bottom' }, h('div', { class: 'column' }, el.planLine, el.composer.root));
  main.append(el.band, el.scroller, el.jump, el.bottom, el.live);
  // Pinned to the bottom while the person is there, whatever changes the height
  // (new rows, rows measured late by content-visibility, a card appearing).
  new ResizeObserver(() => { if (atBottom) el.scroller.scrollTop = el.scroller.scrollHeight; }).observe(el.column);

  on(['current', 'view'], render);
  on(['events'], () => appendNew());
  on(['events'], watchContext);
  on(['ctx'], () => { el.composer.update(); });
  on(['pending'], () => { renderPending(); renderBand(); });
  on(['delta'], () => renderStream());
  on(['shell'], () => { updateBlocks(); renderShells(); });
  on(['events'], () => renderShells());
  setInterval(tickBlocks, 1000);
  on(['sessions', 'runstatus'], () => { renderHeader(); el.composer.update(); renderPlanLine(); renderAhead(); syncRewind(); });
  on(['panels'], renderPlanLine);
  setInterval(() => { const s = currentSession(); if (s && isLive(s.status)) renderHeader(); }, 1000);
}

function render() {
  if (state.view !== 'run') return;
  shown = state.current;
  atBottom = true; unseen = 0; el.jump.hidden = true;
  el.composer.update();
  if (!shown) return renderHome();
  const r = runOf(shown);
  el.header = h('header', { class: 'run-head' });
  el.log = h('div', { class: 'transcript', role: 'log', 'aria-label': 'Steps of this run' });
  el.more = h('div', { class: 'more-slot' });
  el.pending = h('div', { class: 'pending' });
  el.stream = h('div', { class: 'say streaming', hidden: true, 'aria-hidden': 'true' });   // the logged reply is announced, not each piece
  el.shells = h('div', { class: 'live-shells' });
  el.ahead = h('ol', { class: 'ahead', 'aria-label': 'Steps still to come' });
  el.rail = h('div', { class: 'rail' }, el.more, el.log, el.shells, el.stream, el.pending, el.ahead);
  liveRows.clear();
  el.bandKind = null;               // a run just opened does not animate its band
  nextNo = 0;
  clear(el.column, el.header, el.rail);
  renderHeader();
  if (r.load === 'idle' || r.load === 'loading') {
    el.log.append(skeleton());
    if (r.load === 'idle') loadRun(shown);
    return;
  }
  if (r.load === 'error') {
    el.log.append(errorBox(`The steps of this run could not be loaded. ${r.error}`, () => { r.load = 'idle'; render(); }));
    return;
  }
  firstShown = Math.max(0, r.events.length - PAGE);
  rendered = firstShown;
  nextNo = countSteps(r, firstShown);
  seenCtx = r.events.length;
  refreshContext(shown);          // once when the view opens; again after an end or a compaction
  renderMore();
  appendNew(true);
  renderShells();
  renderPending();
  renderPlanLine();
  requestAnimationFrame(() => scrollToEnd(false));
}

function renderHome() {
  el.header = null;
  renderBand();
  const recent = state.sessions.slice(0, 5);
  const starters = [
    ['globe', 'Research something', 'Gather facts from the web and save a concise answer.', 'Research a topic on the web and write the key findings to a file in my working folder.'],
    ['file', 'Organise files', 'Sort a folder, rename documents, or make an index.', 'Look through my working folder, organise the files into sensible groups, and write an index of what you changed.'],
    ['app', 'Work in an app', 'Use a desktop app with approvals before anything risky.', 'Open the relevant desktop app and help me complete this task: '],
  ];
  clear(el.column, h('div', { class: 'home' },
    h('h1', { class: 'home-title' },
      h('span', { class: 'title-line title-line-one' }, 'What will you set'),
      h('span', { class: 'title-line title-line-two' }, 'in motion?')),
    h('p', { class: 'muted home-copy' }, 'Start with a clear outcome. You stay in control whenever a task needs approval.'),
    h('div', { class: 'home-signals', 'aria-label': 'Available capabilities' },
      h('span', null, h('i', { 'aria-hidden': 'true' }), 'Research'),
      h('span', null, h('i', { 'aria-hidden': 'true' }), 'Desktop control'),
      h('span', null, h('i', { 'aria-hidden': 'true' }), 'File work')),
    h('div', { class: 'starter-grid', role: 'group', 'aria-label': 'Task ideas' }, starters.map(([name, title, detail, goal]) =>
      h('button', { class: 'starter-card', type: 'button', onclick: () => openNewTask(goal) },
        h('span', { class: 'starter-icon', 'aria-hidden': 'true' }, icon(name)),
        h('span', { class: 'starter-copy' }, h('strong', null, title), h('span', null, detail))))),
    recent.length ? h('div', { class: 'home-recent' },
      h('div', { class: 'home-recent-head' }, h('h2', { class: 'label' }, 'Recent activity'), h('span', { class: 'small muted' }, `${recent.length} shown`)),
      recent.map((s) => h('button', { class: 'home-row', type: 'button', onclick: () => set({ current: s.id }) },
        statusDot(s.status), h('span', { class: 'ell' }, s.goal), h('span', { class: 'muted small' }, STATUS[s.status] || '')))) : null));
  el.planLine.hidden = true;
  el.scroller.scrollTop = 0;       // the start page opens at its top, not where the last run was scrolled
}

// --- header ---

function renderHeader() {
  if (!el.header || !shown) return;
  const s = currentSession();
  const r = runOf(shown);
  const goal = s?.goal || r.events.find((e) => e.type === 'start')?.goal || 'Untitled run';
  const status = r.status || s?.status;
  const started = toMs(s?.started);
  const secs = isLive(status) && started ? liveSeconds(started, status, s?.paused) : s?.seconds;
  const t = totals(r);            // over every turn that has ended; the session's own figures until one has
  const turn = turnOf(r, s);
  const facts = [
    h('span', { class: `status st-${turn?.[0] || 'none'}` }, statusDot(status), statusWords(turn, status)),
    t.turns > 1 ? h('span', null, `${t.turns} turns`) : null,
    secs != null ? h('span', null, duration(secs)) : null,
    (t.turns ? t.steps : s?.steps) ? h('span', null, `${t.turns ? t.steps : s.steps} step${(t.turns ? t.steps : s.steps) === 1 ? '' : 's'}`) : null,
    (t.turns ? t.cost : s?.cost) != null ? h('span', null, money(t.turns ? t.cost : s.cost)) : null,
    t.cache != null ? h('span', { title: 'Share of all input read from the provider\'s cache' }, `${pct(t.cache)} cached`) : null,
    started ? h('span', null, `Started ${clockTime(started)}`) : null,
  ].filter(Boolean);
  const actions = [];
  if (status === 'running' || status === 'waiting') actions.push(button('Pause', () => act('pause'), { icon: 'pause', kind: 'quiet', title: 'Pause before the next step; a step under way finishes first' }));
  if (status === 'paused') actions.push(button('Resume', () => act('unpause'), { icon: 'play', kind: 'primary' }));
  if (status === 'stopped') actions.push(button('Resume', () => act('resume'), { icon: 'play' }));
  if (status) actions.push(button('Checkpoint', () => addCheckpoint(), { icon: 'bookmark', kind: 'quiet', title: 'Mark this point; a finished run can be rewound to it' }));
  if (status && !isLive(status)) actions.push(button('Run again', () => openNewTask(goal), { icon: 'play', kind: 'quiet' }));
  if (s?.workdir || s?.folder) actions.push(button('Show folder', () => post('/api/reveal', { path: s.folder || s.workdir }).catch(fail), { icon: 'folder', kind: 'quiet' }));
  if (status && !isLive(status)) actions.push(exportMenu());
  if (status && !isLive(status)) actions.push(removeButton());
  clear(el.header,
    h('h1', { class: 'goal' }, goal),
    h('div', { class: 'facts' }, facts),
    actions.length ? h('div', { class: 'head-actions', role: 'toolbar', 'aria-label': 'Run actions' }, actions) : null);
  renderBand();
}

// --- the turn band: whose turn it is, in words and colour (docs/designs/app-visual.md) ---

// The status in the header says the same as the band, in a few words: never just "Done" for an
// answer nobody checked.
function statusWords(turn, status) {
  const k = turn?.[0];
  if (k === 'need') return 'Waiting for you';
  if (k === 'work') return 'Running';
  if (k === 'done') return 'Done, verified';
  if (k === 'unsure') return 'Done, not verified';
  if (k === 'doubt') return 'Doubted: check disagreed';
  return STATUS[status] || status || '';
}

const firstLine = (t) => String(t || '').split('\n').map((x) => x.trim()).find(Boolean) || '';

// The state a run is in, as the band says it. Filled only when it is working or needs the person.
function turnOf(r, s) {
  const status = r.status || s?.status;
  const q = r.pending[0];
  if (q || status === 'waiting') {
    const line = !q ? 'The agent is waiting for you.' : q.kind === 'question' ? firstLine(q.question) : q.what || summarize(q.tool, q.args, '').text;
    return ['need', 'Your answer is needed', line];
  }
  if (status === 'running') {
    const steps = planOf(shown);
    const i = steps ? steps.findIndex((x) => x.status === 'in_progress') : -1;
    return ['work', 'cuse is working', i >= 0
      ? [h('span', { class: 'num' }, `Step ${i + 1} of ${steps.length}`), `: ${steps[i].text}`]
      : [h('span', { class: 'num' }, `Step ${nextNo + 1}`)]];
  }
  if (status === 'paused') {
    const key = state.info?.config?.desktop?.handover_key;
    return ['paused', 'Paused for you', key ? `${key} hands it back.` : 'Resume hands it back.'];
  }
  if (!status) return null;
  let end = null;
  for (let i = r.events.length - 1; i >= 0; i--) if (r.events[i].type === 'end') { end = r.events[i]; break; }
  const verified = end?.verified ?? s?.verified;
  if (status === 'done') {
    // The answer itself sits in the result card below; the band only says it was checked.
    if (verified === 'yes') return ['done', 'Done and verified', end?.answer ? '' : 'The run ended without an answer.'];
    return ['unsure', 'Done, not verified', verified === 'no' ? 'The check did not agree with the answer.' : 'The answer was not checked.'];
  }
  if (status === 'doubted') return ['doubt', 'Doubted: needs your review', `Not confirmed: ${firstLine(String(verified || '').replace(/^doubted:\s*/, '')) || 'the check did not agree'}`];
  return ['stop', STATUS[status] || 'Stopped', firstLine(end?.error) || firstLine(end?.answer) || (status === 'stopped' ? 'Stopped before it finished.' : '')];
}

function renderBand() {
  if (!el.band) return;
  const t = state.view === 'run' && shown && el.header ? turnOf(runOf(shown), currentSession()) : null;
  el.band.hidden = !t;
  if (!t) { el.bandKind = null; return; }
  const [kind, words, line] = t;
  if (el.band.dataset.turn !== kind) {
    el.band.dataset.turn = kind;
    el.band.className = `band ${kind === 'work' || kind === 'need' ? 'filled ' : ''}${kind}`;
    // The one moment that moves: the band fills from the left when the run turns to the person.
    if (kind === 'need' && el.bandKind && el.bandKind !== 'need') { void el.band.offsetWidth; el.band.classList.add('fill-in'); }
  }
  el.bandKind = kind;
  if (el.bandWords.textContent !== words) el.bandWords.textContent = words;
  clear(el.bandLine, line);
  el.bandLine.hidden = !line || (Array.isArray(line) && !line.length);
}

function removeButton() {
  let armed = false;
  const b = button('Remove', async () => {
    if (!armed) { armed = true; b.lastChild.textContent = 'Remove for good'; b.classList.add('danger'); setTimeout(() => { armed = false; b.lastChild.textContent = 'Remove'; b.classList.remove('danger'); }, 4000); return; }
    try {
      await del(`/api/sessions/${enc(shown)}`);
      state.runs.delete(shown);
      set({ current: null, sessions: state.sessions.filter((x) => x.id !== shown) });
      toast('Run removed.');
    } catch (e) { fail(e); }
  }, { icon: 'trash', kind: 'quiet' });
  return b;
}

async function act(what) {
  try { await post(`/api/sessions/${enc(shown)}/${what}`); refreshSessions(); }
  catch (e) { fail(e); }
}

const fail = (e) => toast(e.message, 'error');

// A run that is not going writes its checkpoint with no listener: fetch the new event.
async function addCheckpoint() {
  const r = runOf(shown);
  const n = r.events.filter((e) => e.type === 'checkpoint').length + 1;
  try {
    await post(`/api/sessions/${enc(shown)}/checkpoint`, { label: `Checkpoint ${n}` });
    toast(`Checkpoint ${n} marked.`);
    if (!isLive(r.status || currentSession()?.status)) { r.load = 'idle'; loadRun(shown); }
  } catch (e) { fail(e); }
}

function exportMenu() {
  const close = () => { menu.hidden = true; b.setAttribute('aria-expanded', 'false'); };
  const menu = h('div', { class: 'menu', role: 'menu', hidden: true },
    [['md', 'Markdown report'], ['json', 'Event log (JSON)']].map(([fmt, label]) =>
      h('button', { class: 'menu-item', type: 'button', role: 'menuitem', onclick: () => { close(); exportAs(fmt); } }, label)));
  const b = button('Export', () => {
    const open = menu.hidden;
    menu.hidden = !open; b.setAttribute('aria-expanded', String(open));
    if (open) menu.querySelector('button').focus();
  }, { icon: 'download', kind: 'quiet', 'aria-haspopup': 'menu', 'aria-expanded': 'false' });
  menu.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') { ev.stopPropagation(); close(); b.focus(); } });
  menu.addEventListener('focusout', (ev) => { if (!menu.contains(ev.relatedTarget) && ev.relatedTarget !== b) close(); });
  return h('span', { class: 'menu-wrap' }, b, menu);
}

const exportAs = (fmt) => exportRun(shown, fmt);

export async function exportRun(id, fmt = 'md') {
  if (!id) { toast('Open a run first.', 'error'); return; }
  try {
    const f = await get(`/api/sessions/${enc(id)}/export?format=${fmt}`);
    const url = URL.createObjectURL(new Blob([f.content], { type: f.kind }));
    const a = h('a', { href: url, download: f.filename, hidden: true });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    toast(`Saved ${f.filename} to your downloads.`);
  } catch (e) { fail(e); }
}

function rewindTo(e) {
  const label = e.label || 'this checkpoint';
  confirmSheet({
    title: 'Rewind to this checkpoint?',
    lines: [
      `Files this run changed after “${label}” are put back from their backups, and a new run starts from this point. This run is kept as it is.`,
      'Clicks, sent messages and commands that already ran are not undone. Files the run created after the checkpoint stay where they are.',
    ],
    confirm: 'Rewind',
    onConfirm: async () => {
      const res = await post(`/api/sessions/${enc(shown)}/rewind`, { seq: e.seq });
      await refreshSessions();
      set({ current: res.id, view: 'run' });
      const n = res.restored?.length || 0;
      toast(`Rewound. ${n ? `${n} file${n === 1 ? '' : 's'} put back. ` : ''}Write the next request to carry on.`);
    },
  });
}

function checkpointRow(e, r) {
  const live = isLive(r.status || currentSession()?.status);
  return h('div', { class: 'checkpoint', dataset: { say: `Checkpoint: ${e.label || ''}` } },
    icon('bookmark'), h('span', { class: 'checkpoint-label' }, e.label || 'Checkpoint'),
    e.t ? h('span', { class: 'secs' }, clockTime(toMs(e.t))) : null, h('span', { class: 'spacer' }),
    button('Rewind here', () => rewindTo(e), { kind: 'quiet small rewind', icon: 'undo', hidden: live }));
}

function syncRewind() {
  if (!el.log || !shown) return;
  const live = isLive(runOf(shown).status || currentSession()?.status);
  el.log.querySelectorAll('.rewind').forEach((b) => { b.hidden = live; });
}

// --- transcript ---

function renderMore() {
  clear(el.more);
  if (firstShown > 0) {
    el.more.append(h('button', { class: 'more', type: 'button', onclick: showEarlier }, `Show ${Math.min(PAGE, firstShown)} earlier events (${firstShown} hidden)`));
  }
}

function showEarlier() {
  const r = runOf(shown);
  const from = Math.max(0, firstShown - PAGE);
  const frag = document.createDocumentFragment();
  const ctx = context(r, from);
  ctx.n = countSteps(r, from);
  for (let i = from; i < firstShown; i++) { const row = rowFor(r.events[i], ctx, r); if (row) frag.append(row); }
  const before = el.scroller.scrollHeight;
  el.log.prepend(frag);
  el.scroller.scrollTop += el.scroller.scrollHeight - before;
  firstShown = from;
  renderMore();
}

// Tool steps before index `upto`: the next one on the rail carries this number plus one.
function countSteps(r, upto) {
  let n = 0;
  for (let i = 0; i < upto; i++) if (r.events[i].type === 'tool' && r.events[i].name !== 'finish') n++;
  return n;
}

function context(r, upto) {
  // What rows need from earlier events: the last verify before the end card.
  let verify = null;
  for (let i = upto - 1; i >= 0 && i >= upto - 50; i--) if (r.events[i].type === 'verify') { verify = r.events[i]; break; }
  return { verify };
}

function appendNew(initial = false) {
  if (!shown || state.view !== 'run' || !el.log) return;
  const r = runOf(shown);
  if (r.load !== 'ready') { if (!initial) render(); return; }
  if (rendered >= r.events.length) return;
  const frag = document.createDocumentFragment();
  const ctx = context(r, rendered);
  ctx.n = nextNo;
  let last = null, added = 0;
  for (; rendered < r.events.length; rendered++) {
    const row = rowFor(r.events[rendered], ctx, r);
    if (row) { frag.append(row); last = row; added++; }
  }
  nextNo = ctx.n;
  el.log.append(frag);
  renderAhead();
  if (!initial) renderBand();
  if (initial) return;
  if (last) el.live.textContent = last.dataset.say || '';
  if (atBottom) requestAnimationFrame(() => scrollToEnd(false));
  else if (added) { unseen += added; el.jump.hidden = false; el.jump.lastChild.textContent = `Jump to latest (${unseen} new)`; }
  renderPlanLine();
  touch('plan');
}

// The live row: the reply as it streams, until the logged assistant event replaces it (O1).
function renderStream() {
  if (!el.stream || !shown) return;
  const s = runOf(shown).stream;
  const text = s && (s.tool ? `Calling ${s.tool}` : (s.text || s.reasoning).trim());
  el.stream.hidden = !text;
  // The tail only, cut at a word so the row does not start mid-word; same text, no rewrite (no flicker).
  const tail = text && text.length > 600 ? `…${text.slice(-600).replace(/^\S*\s/, '')}` : (text || '');
  if (el.stream.textContent !== tail) el.stream.textContent = tail;
  el.stream.classList.toggle('muted', !!(s && !s.text && !s.tool));
  if (text && atBottom) requestAnimationFrame(() => scrollToEnd(false));
}

function onScroll() {
  const s = el.scroller;
  atBottom = s.scrollHeight - s.scrollTop - s.clientHeight < 48;
  if (atBottom) { unseen = 0; el.jump.hidden = true; }
}

function scrollToEnd() {
  // Instant on purpose: a smooth scroll over a long log fights rows being measured on the way.
  el.scroller.scrollTop = el.scroller.scrollHeight;
  atBottom = true; unseen = 0; el.jump.hidden = true;
}

function rowFor(e, ctx, r) {
  switch (e.type) {
    case 'tool': return e.name === 'finish' ? null : toolRow(e, ++ctx.n);
    case 'assistant': {
      const text = (e.message?.content || '').trim();
      return text ? h('div', { class: 'say', dataset: { say: clip(text, 200) } }, prose(text)) : null;
    }
    case 'user': {
      if (e.seq <= 3 && /^Goal: /.test(e.content || '')) return null;   // the goal itself
      if (e.follow_up) return turnDivider(e);
      return h('div', { class: 'you', dataset: { say: 'Your note was added.' } }, h('span', { class: 'you-label' }, 'You'), h('div', { class: 'you-text' }, e.content || ''));
    }
    case 'approval': return approvalLine(e);
    case 'verify': ctx.verify = e; return e.ok ? null : noteRow(e);
    case 'end': return endCard(e, ctx.verify, r);
    case 'checkpoint': return checkpointRow(e, r);
    case 'pause': return h('div', { class: 'hnote pause-note', dataset: { say: e.on ? 'Paused' : 'Resumed' } },
      h('span', { class: 'hnote-line' }, h('span', { class: 'chev' }, icon(e.on ? 'pause' : 'play')), h('span', null, e.on ? 'Paused by you' : 'Resumed')));
    case 'fork': return h('div', { class: 'hnote fork-note', dataset: { say: 'Rewound from an earlier run' } },
      h('span', { class: 'hnote-line' }, h('span', { class: 'chev' }, icon('undo')), h('span', null, 'Rewound to here from an earlier run.'),
        button('Open the original', () => set({ current: e.source }), { kind: 'link' })));
    case 'project_settings':       // logged at run start: the project file's widening keys, ignored
      return noteRow({ type: e.type, note: e.note, content: (e.ignored || []).map(String).join('\n') });
    case 'change': case 'start': case 'system': return null;
    default: return NOTES.has(e.type) ? noteRow(e) : noteRow(e);
  }
}

function toolRow(e, n) {
  const s = summarize(e.name, e.args, e.content, e.data);
  const failed = e.ok === false, nochange = e.changed === false;
  const body = h('div', { class: 'step-body', hidden: true });
  const line = h('button', { class: 'step-line', type: 'button', 'aria-expanded': 'false' },
    h('span', { class: `kind${failed ? ' bad' : ''}` }, icon(s.icon)),
    h('span', { class: 'step-text' }, h('span', { class: 'what' }, s.text), s.detail ? h('span', { class: 'detail mono' }, s.detail) : null),
    failed ? h('span', { class: 'tag bad' }, icon('alert'), 'Failed') : null,
    !failed && nochange ? h('span', { class: 'tag' }, 'No change') : null,
    e.seconds >= 0.05 ? h('span', { class: 'secs' }, duration(e.seconds)) : h('span', { class: 'secs' }),
    h('span', { class: 'chev' }, icon('chevronRight')));
  line.addEventListener('click', () => {
    const open = line.getAttribute('aria-expanded') !== 'true';
    line.setAttribute('aria-expanded', String(open));
    if (open && !body.firstChild) fillBody(body, e);
    body.hidden = !open;
  });
  // A command that streamed in this window keeps its terminal under the step; shell_output reads one, so it gets none.
  const streamed = e.name === 'shell_run' && e.call_id ? runOf(shown).shells.get(e.call_id) : null;
  const term = streamed ? termBlock({ sid: shown, call: e.call_id, shell: streamed, e }).root : null;
  return h('div', { class: `step${failed ? ' failed' : ''}`, dataset: { say: `${s.text}${failed ? ', failed' : ''}` } },
    railMark(n, failed ? 'bad' : 'done'), line, term, body);
}

// A step's number and its node on the rail; for sight only, the row itself says the rest.
function railMark(n, kind) {
  return [n ? h('span', { class: 'step-n', 'aria-hidden': 'true' }, String(n)) : null, h('span', { class: `node ${kind}`, 'aria-hidden': 'true' })];
}

function fillBody(body, e) {
  const args = e.args && Object.keys(e.args).length ? JSON.stringify(e.args, null, 2) : '';
  const content = typeof e.content === 'string' ? e.content : JSON.stringify(e.content, null, 2);
  const stored = e.name === 'shell_run' && !(e.call_id && runOf(shown).shells.has(e.call_id));   // after a reload: the same terminal, from the result
  body.append(
    args ? block('Arguments', args) : null,
    stored ? termBlock({ sid: shown, call: e.call_id, e }).root : block(e.ok === false ? 'Result (failed)' : 'Result', content || '(nothing returned)'),
    h('div', { class: 'step-actions' }, button('Open trace', () => openTrace(shown, e.seq), { kind: 'quiet small', icon: 'branch' })),
  );
}

function block(title, text) {
  const CAP = 20000;
  const pre = h('pre', { class: 'mono code' }, text.length > CAP ? text.slice(0, CAP) : text);
  const wrap = h('div', { class: 'block' },
    h('div', { class: 'block-head' }, h('span', { class: 'label' }, title), iconButton('copy', `Copy ${title.toLowerCase()}`, () => copy(text))),
    pre);
  if (text.length > CAP) wrap.append(button(`Show all ${count(text.length)} characters`, (ev) => { pre.textContent = text; ev.currentTarget.remove(); }, { kind: 'quiet small' }));
  return wrap;
}

// --- the terminal block: one command, as it runs and after ---

const TAIL = 12;                   // lines shown until "Show all"
const blocks = new Set();          // the blocks that follow a live command
const liveRows = new Map();        // call id -> block shown at the end of the stream until its step row arrives

// What a stored shell_run result says, in the shape a live command has.
function storedShell(e) {
  const { text, code } = storedOutput(e?.content);
  const exit = typeof e?.data?.exit === 'number' ? e.data.exit : code;
  const stopped = /^\s*(<data[^>]*>\s*)?stopped by the person/i.test(typeof e?.content === 'string' ? e.content : '');
  return {
    command: e?.args?.command || '', lines: stripUnsafe(text).replace(/\n+$/, '').split('\n'), started: 0, done: true,
    code: exit ?? null, seconds: e?.data?.seconds ?? e?.seconds ?? null, stopped,
    timedOut: exit == null && !stopped && /timed out/i.test(String(e?.content || '').slice(0, 300)), failed: e?.ok === false,
  };
}

/**
 * A terminal block for one command. `shell` is the live record in the store (it keeps
 * filling and the block follows it); without it the block is drawn from the stored result `e`.
 * Text goes in through text nodes only; colour classes come from term.js's fixed set.
 */
export function termBlock({ sid, call, shell = null, e = null, flat = false }) {
  const fixed = shell ? null : storedShell(e);
  const cur = () => shell || fixed;
  let expanded = flat, follow = true, finalDrawn = false, queued = false;
  const prompt = h('div', { class: 'term-prompt mono' });
  const pre = h('pre', { class: 'term-out mono', tabindex: '0', 'aria-label': 'Command output' });
  pre.addEventListener('scroll', () => { follow = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 8; });
  const time = h('span', { class: 'secs term-time' });
  const badge = h('span', { class: 'term-badge', hidden: true });
  const err = h('span', { class: 'error-text small', hidden: true });
  const toggle = button('', () => { expanded = !expanded; draw(); }, { kind: 'quiet small' });
  const stop = button('Stop command', async () => {
    stop.disabled = true; err.hidden = true;
    try { await post(`/api/sessions/${enc(sid)}/calls/${enc(call)}/stop`); }
    catch (x) {
      err.textContent = x.status === 409 ? 'That command is no longer running.' : x.message;
      err.hidden = false;
      if (x.status !== 409) stop.disabled = false;
    }
  }, { kind: 'quiet small', icon: 'stop' });
  const root = h('div', { class: `term${flat ? ' flat' : ''}`, role: 'group', 'aria-label': 'Command output' },
    h('div', { class: 'term-head' }, prompt, time, badge),
    pre,
    h('div', { class: 'term-foot' }, toggle, stop, err));

  function stateOf(s) {
    if (!s.done) return 'running';
    if (s.stopped) return 'stopped';
    if (typeof s.code === 'number') return s.code === 0 ? 'ok' : 'bad';
    return s.timedOut || shell ? 'timeout' : s.failed ? 'failed' : 'none';
  }
  function tickTime() {
    const s = cur();
    const secs = s.done || !s.started ? s.seconds : (Date.now() - s.started) / 1000;
    time.textContent = secs == null ? '' : duration(secs);
  }
  function draw() {
    const s = cur();
    prompt.textContent = promptFor(navigator.platform) + (s.command || '');
    let lines = s.lines.slice();
    if (lines.length && lines[lines.length - 1] === '') lines.pop();
    const hidden = !expanded && lines.length > TAIL;
    if (hidden) lines = lines.slice(-TAIL);
    pre.replaceChildren();
    for (const seg of parseSgr(lines.join('\n'))) {
      if (seg.cls) { const sp = document.createElement('span'); sp.className = seg.cls; sp.textContent = seg.text; pre.append(sp); }
      else pre.append(document.createTextNode(seg.text));
    }
    pre.hidden = !lines.length;
    pre.classList.toggle('open', expanded && !flat);
    toggle.hidden = flat || s.lines.length <= TAIL + 1;
    toggle.lastChild.textContent = expanded ? 'Show less' : `Show all (${s.lines.length - (s.lines[s.lines.length - 1] === '' ? 1 : 0)} lines)`;
    const st = stateOf(s);
    root.dataset.state = st;
    badge.hidden = st === 'running' || st === 'none';
    badge.className = `term-badge ${st}`;
    badge.textContent = { ok: 'exit 0', bad: `exit ${s.code}`, stopped: 'stopped', timeout: 'timed out', failed: 'failed' }[st] || '';
    stop.hidden = st !== 'running' || !shell;
    tickTime();
    if (follow) pre.scrollTop = pre.scrollHeight;
    finalDrawn = st !== 'running';
  }
  const handle = {
    root, draw, tickTime, done: () => cur().done,
    update() {                       // coalesced: at most one redraw a frame
      if (queued || finalDrawn && cur().done) return;
      queued = true;
      requestAnimationFrame(() => { queued = false; draw(); });
    },
  };
  draw();
  if (shell) blocks.add(handle);
  return handle;
}

function updateBlocks() {
  for (const b of blocks) {
    if (b.root.isConnected) b.seen = true;
    else if (b.seen) { blocks.delete(b); continue; }
    b.update();
  }
}

function tickBlocks() {
  for (const b of blocks) {
    if (!b.root.isConnected) { if (b.seen) blocks.delete(b); continue; }
    if (!b.done()) b.tickTime();
  }
}

// A command running with no step row yet shows as a live row at the end of the stream.
function renderShells() {
  if (!el.shells || !shown || state.view !== 'run') return;
  const r = runOf(shown);
  if (r.load !== 'ready') return;
  const claimed = new Set();
  for (const e of r.events) if (e.type === 'tool' && e.call_id) claimed.add(e.call_id);
  let added = false;
  for (const [call, sh] of r.shells) {
    const have = liveRows.get(call);
    if (claimed.has(call)) { if (have) { have.root.remove(); liveRows.delete(call); } continue; }
    if (!have) { const b = termBlock({ sid: shown, call, shell: sh }); liveRows.set(call, b); el.shells.append(b.root); added = true; }
  }
  if (added && atBottom) requestAnimationFrame(() => scrollToEnd(false));
}

async function copy(text) {
  if (await copyText(text)) toast('Copied to clipboard.');
  else toast('Clipboard access is unavailable in this window.', 'error');
}

function noteRow(e) {
  const text = noteText(e);
  const detail = e.content || e.summary || e.note || (e.stubs ? Object.values(e.stubs).join('\n') : '') || e.reason || '';
  const body = h('pre', { class: 'mono note-body', hidden: true }, detail);
  const btn = h('button', { class: 'hnote-line', type: 'button', 'aria-expanded': 'false', disabled: !detail },
    h('span', { class: 'chev' }, icon(detail ? 'chevronRight' : 'dot')), h('span', null, text));
  btn.addEventListener('click', () => { const o = body.hidden; body.hidden = !o; btn.setAttribute('aria-expanded', String(o)); });
  return h('div', { class: 'hnote', dataset: { say: text } }, btn, body);
}

function approvalLine(e) {
  if (e.verdict === 'allow') return null;
  if (e.verdict === 'deny') {
    return h('div', { class: 'gate deny', dataset: { say: 'An action was blocked.' } }, icon('shield'),
      h('span', null, h('strong', null, 'Blocked: '), e.reason || 'the rules do not allow this'));
  }
  if (!e.answer) return null;
  const no = e.answer === 'no';
  return h('div', { class: `gate${no ? ' deny' : ''}`, dataset: { say: ANSWER[e.answer] } }, icon('shield'),
    h('span', null, h('strong', null, `${ANSWER[e.answer] || e.answer}: `), e.reason || e.tool || ''));
}

// A turn is one request and everything up to its end event; the first turn is the goal.
function turnDivider(e) {
  return h('div', { class: 'turn-divider', role: 'separator', dataset: { say: `Turn ${e.turn || ''}: ${e.request || ''}` } },
    h('div', { class: 'turn-head' }, h('span', { class: 'turn-n' }, `Turn ${e.turn || ''}`.trim()),
      e.effort ? h('span', { class: 'tag' }, `Effort ${e.effort}`) : null,
      h('span', { class: 'spacer' }), e.t ? h('span', { class: 'secs' }, clockTime(toMs(e.t))) : null),
    h('div', { class: 'turn-text' }, e.request || e.content || ''));
}

const pct = (v) => `${Math.round(v > 1 ? v : v * 100)}%`;

// Totals over the end events: cost and steps summed, cache hit = cached / prompt over all of them.
function totals(r) {
  if (r._tot && r._tot.n === r.events.length) return r._tot;
  const t = { n: r.events.length, turns: 0, steps: 0, cost: 0, cache: null };
  let prompt = 0, cached = 0;
  for (const e of r.events) {
    if (e.type !== 'end') continue;
    t.turns++; t.steps += e.steps || 0; t.cost += e.usage?.cost || 0;
    prompt += e.usage?.prompt || 0; cached += e.usage?.cached || 0;
  }
  if (prompt) t.cache = cached / prompt;
  return (r._tot = t);
}

function endCard(e, verify, r) {
  const usage = e.usage || {};
  const tokens = (usage.prompt || 0) + (usage.completion || 0);
  const check = e.verified === 'yes' || verify?.ok ? 'Agreed' : e.verified === 'no' || e.status === 'doubted' || /^doubted/.test(String(e.verified || '')) || verify?.ok === false ? 'Did not agree' : 'Not checked';
  const ok = e.status === 'done';
  const sure = ok && check === 'Agreed';
  const title = !ok ? STATUS[e.status] || e.status : sure ? 'Done and verified' : 'Done, not verified';
  const chip = { Agreed: ['yes', 'check', 'Verified by the check'], 'Did not agree': ['no', 'alert', 'The check did not agree'], 'Not checked': ['none', 'alert', 'Not verified'] }[check];
  const turn = r.events.filter((x) => x.type === 'end' && x.seq <= e.seq).length;
  const several = r.events.some((x) => x.type === 'end' && x.seq !== e.seq);
  return h('section', { class: `end-card ${sure ? 'ok' : ok ? 'unsure' : 'notok'}`, 'aria-label': several ? `Result of turn ${turn}` : 'Result', dataset: { say: `${several ? `Turn ${turn}` : 'Run'} ended: ${STATUS[e.status] || e.status}` } },
    h('div', { class: 'end-head' }, statusDot(e.status), h('h2', null, title), several ? h('span', { class: 'small muted' }, `Turn ${turn}`) : null),
    e.answer ? h('div', { class: 'answer' }, prose(e.answer)) : null,
    e.error ? h('p', { class: 'error-text' }, e.error) : null,
    e.status === 'doubted' && e.verified ? h('p', { class: 'error-text', style: 'white-space: pre-line' }, `Not confirmed by the check:\n${String(e.verified).replace(/^doubted:\s*/, '')}`) : null,
    !e.answer && !e.error ? h('p', { class: 'muted' }, 'The run ended without an answer.') : null,
    // What matters after the answer: was it checked. The figures sit beside it; the rest folds away.
    h('div', { class: 'end-meta' },
      h('span', { class: `check-chip ${chip[0]}` }, icon(chip[1]), chip[2]),
      e.steps != null ? h('span', { class: 'num' }, `${e.steps} step${e.steps === 1 ? '' : 's'}`) : null,
      duration(e.seconds) ? h('span', { class: 'num' }, duration(e.seconds)) : null,
      usage.cost != null ? h('span', { class: 'num' }, money(usage.cost)) : null,
      h('details', { class: 'end-more' }, h('summary', null, 'Details'),
        h('dl', { class: 'end-facts' },
          fact('Check', check, check === 'Agreed' ? '' : 'warn'), fact('Steps', e.steps ?? '—'), fact('Time', duration(e.seconds) || '—'),
          fact('Tokens', tokens ? count(tokens) : '—'), fact('Reasoning', usage.reasoning != null ? count(usage.reasoning) : '—'),
          fact('Cached', usage.cache_hit != null ? pct(usage.cache_hit) : '—'), fact('Cost', usage.cost != null ? money(usage.cost) : '—')))));
}

const fact = (k, v, cls = '') => h('div', { class: `fact ${cls}` }, h('dt', null, k), h('dd', null, String(v)));

// --- waiting cards ---

function renderPending() {
  if (!el.pending || !shown) return;
  const r = runOf(shown);
  clear(el.pending, r.pending.map((q) => (q.kind === 'question' ? questionCard(q) : approvalCard(q))));
  if (r.pending.length && atBottom) requestAnimationFrame(() => scrollToEnd(false));
  renderAhead();
  if (r.pending.length) el.live.textContent = r.pending[0].kind === 'question' ? 'The agent asked you a question.' : 'The agent is waiting for your permission.';
}

export function answer(rid, body) {
  return post(`/api/requests/${enc(rid)}`, body).then(() => {
    for (const r of state.runs.values()) r.pending = r.pending.filter((p) => p.id !== rid);
    touch('pending');
  }, fail);
}

const CHOICES = [['once', 'Allow once'], ['session', 'Allow for this run'], ['always', 'Always allow'], ['no', "Don't allow"]];

// When each request first appeared; a re-render keeps the time, so the key guard in app.js
// measures from the first sight, not the last redraw.
const SEEN = new Map();
function firstSeen(id) {
  if (!SEEN.has(id)) { SEEN.set(id, performance.now()); if (SEEN.size > 200) SEEN.delete(SEEN.keys().next().value); }
  return SEEN.get(id);
}

function approvalCard(q) {
  const s = summarize(q.tool, q.args, '');
  const secs = state.info?.config?.limits?.approval_seconds;
  const details = h('pre', { class: 'mono code', hidden: true }, JSON.stringify(q.args ?? {}, null, 2));
  const toggle = h('button', { class: 'link', type: 'button', 'aria-expanded': 'false', onclick: () => { details.hidden = !details.hidden; toggle.setAttribute('aria-expanded', String(!details.hidden)); } }, 'Show the exact action');
  // One answer per card: the buttons lock on the first click (a double click cannot send two),
  // and unlock if the answer fails to reach the server.
  const pick = (a) => {
    const btns = [...actions.querySelectorAll('button')];
    if (btns.some((b) => b.disabled)) return;
    btns.forEach((b) => { b.disabled = true; });
    answer(q.id, { answer: a }).then(() => { if (state.runs.get(state.current)?.pending.some((p) => p.id === q.id)) btns.forEach((b) => { b.disabled = false; }); });
  };
  const actions = h('div', { class: 'card-actions' }, CHOICES.map(([a, label], i) =>
    h('button', { class: `btn ${i === 0 ? 'primary' : ''} ${a === 'no' ? 'deny' : ''}`, type: 'button', onclick: () => pick(a), 'aria-keyshortcuts': String(i + 1) },
      h('kbd', null, String(i + 1)), h('span', null, label))));
  return h('section', { class: 'card ask', role: 'group', 'aria-label': 'Permission needed', dataset: { rid: q.id, shown: String(firstSeen(q.id)) } },
    railMark(nextNo + 1, 'now'),
    h('div', { class: 'card-head' }, icon('shield'), h('h2', null, 'Allow this action?')),
    h('p', { class: 'what' }, q.what || s.text),
    q.why ? h('p', { class: 'muted' }, q.why) : null,
    h('div', { class: 'card-tool' }, icon(s.icon), h('span', { class: 'mono' }, q.tool || ''), s.detail ? h('span', { class: 'mono muted ell' }, s.detail) : null, h('span', { class: 'spacer' }), toggle),
    details,
    actions,
    secs ? h('p', { class: 'small muted' }, `No answer in ${duration(secs)} counts as don't allow.`) : null);
}

function questionCard(q) {
  const ta = h('textarea', { class: 'input', rows: 3, 'aria-label': 'Your answer', placeholder: 'Type your answer' });
  const send = () => { const text = ta.value.trim(); if (text) answer(q.id, { text }); else ta.focus(); };
  ta.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); send(); } });
  const card = h('section', { class: 'card ask', role: 'group', 'aria-label': 'Question from the agent', dataset: { rid: q.id } },
    railMark(0, 'now'),
    h('div', { class: 'card-head' }, icon('question'), h('h2', null, 'The agent asks')),
    h('p', { class: 'what' }, q.question || ''),
    ta,
    h('div', { class: 'card-actions' }, h('span', { class: 'small muted' }, 'Ctrl+Enter to send'), h('span', { class: 'spacer' }),
      button("Don't answer", () => answer(q.id, { text: '' , answer: 'no' }), { kind: 'quiet' }),
      button('Send answer', send, { kind: 'primary' })));
  if (!document.activeElement || document.activeElement === document.body) setTimeout(() => ta.focus(), 0);
  return card;
}

// --- plan line (when the inspector is hidden) ---

export function planOf(id) {
  const r = runOf(id);
  for (let i = r.events.length - 1; i >= 0; i--) {
    const e = r.events[i];
    if (e.type === 'tool' && e.name === 'update_plan' && Array.isArray(e.args?.steps)) return e.args.steps;
  }
  return null;
}

function renderPlanLine() {
  const s = currentSession();
  const steps = shown && state.view === 'run' ? planOf(shown) : null;
  const live = s && isLive(runOf(shown).status || s.status);
  if (!steps || !live || state.panels.right || (runOf(shown).status || s.status) === 'running') { el.planLine.hidden = true; return; }   // working: the band says the step
  const i = steps.findIndex((x) => x.status === 'in_progress');
  if (i < 0) { el.planLine.hidden = true; return; }
  el.planLine.hidden = false;
  clear(el.planLine, icon('list'), h('span', { class: 'muted' }, `Step ${i + 1} of ${steps.length}`), h('span', { class: 'ell' }, steps[i].text));
}

// Plan steps not started yet hang off the end of the rail as rings, without numbers: one plan
// step may take several tool steps, so a number there would be a guess.
function renderAhead() {
  if (!el.ahead || !shown) return;
  const s = currentSession();
  const r = runOf(shown);
  const steps = isLive(r.status || s?.status) ? planOf(shown) : null;
  const todo = (steps || []).filter((x) => x.status === 'pending').map((x) => x.text);
  const key = todo.join('\n');
  if (el.ahead.dataset.key === key) return;
  el.ahead.dataset.key = key;
  clear(el.ahead, todo.map((text) => h('li', { class: 'ahead-step' }, h('span', { class: 'node next', 'aria-hidden': 'true' }), h('span', null, text))));
}

// --- composer ---

// --- context: the meter in the composer bar, and the figures the panel reads ---

// Loaded when the view opens and after an end or a compaction; there is no timer.
export async function refreshContext(id) {
  const r = runOf(id);
  if (r.ctxLoading) { r.ctxAgain = true; return; }
  r.ctxLoading = true;
  try { r.ctxData = await get(`/api/sessions/${enc(id)}/context`); r.ctxError = ''; }
  catch (e) { r.ctxError = e.message; }
  r.ctxLoading = false;
  if (r.ctxAgain) { r.ctxAgain = false; return refreshContext(id); }
  touch('ctx');
}

function watchContext() {
  if (!shown || state.view !== 'run' || state.current !== shown) return;
  const r = runOf(shown);
  if (r.load !== 'ready') return;
  let again = false;
  for (; seenCtx < r.events.length; seenCtx++) if (['end', 'compaction'].includes(r.events[seenCtx].type)) again = true;
  if (again) refreshContext(shown); else el.composer.update();
}

// The latest assistant event's prompt tokens over the model's limit; after a compaction the server's own figure.
export function meterInfo(id) {
  const c = id && runOf(id).ctxData;
  if (!c || !c.limit) return null;
  const events = runOf(id).events;
  let used = null;
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.type === 'compaction') break;
    if (e.type === 'assistant' && e.usage?.prompt != null) { used = e.usage.prompt; break; }
  }
  if (used == null) used = c.used ?? c.prompt_last_call ?? 0;
  return { used, limit: c.limit, pct: (used / c.limit) * 100 };
}

export const kTokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1).replace(/\.0$/, '')}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));

function openContextPanel() {
  set({ panels: { ...state.panels, right: true }, inspectorTab: 'context' });
  save('cuse.panels', state.panels);
}

function composer() {
  const ta = h('textarea', { class: 'composer-input', rows: 1, id: 'composer', 'aria-label': 'Task' });
  const hint = h('span', { class: 'small muted hint' });
  const context = h('span', { class: 'composer-context' });
  const meterFill = h('span', { class: 'ctx-meter-fill' });
  const meterText = h('span', { class: 'ctx-meter-text' });
  const meter = h('button', { class: 'ctx-meter', type: 'button', hidden: true, title: 'How full the context is. Open the context panel', onclick: openContextPanel },
    h('span', { class: 'ctx-meter-bar', 'aria-hidden': 'true' }, meterFill), meterText);
  const effort = h('select', { class: 'effort-pick', 'aria-label': 'Effort for the next request' },
    EFFORTS.map(([v, l]) => h('option', { value: v }, `Effort: ${l}`)));
  let effortSession = null, effortTouched = false;
  effort.addEventListener('change', () => { effortTouched = true; });
  const stop = button('Stop', () => stopCurrent(), { icon: 'stop', kind: 'quiet', 'aria-keyshortcuts': 'Control+.' });
  const options = button('Options', () => openNewTask(ta.value), { kind: 'quiet' });
  const newTask = button('New task', () => openNewTask(), { kind: 'quiet', hidden: true, title: 'Start a separate task' });
  const send = button('Start task', () => submit(), { kind: 'primary', 'aria-keyshortcuts': 'Control+Enter' });
  const root = h('div', { class: 'composer' }, ta, h('div', { class: 'composer-bar' }, effort, context, meter, h('span', { class: 'spacer' }), hint, options, newTask, stop, send));
  const grow = () => { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 200) + 'px'; };
  ta.addEventListener('input', grow);
  ta.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); submit(); }
    else if (ev.key === 'Escape' && !ev.isComposing) { ev.preventDefault(); ta.blur(); }   // Esc leaves the field; the text stays
  });
  let busy = false;

  function live() {
    const s = currentSession();
    return !!(s && state.view === 'run' && isLive(runOf(s.id).status || s.status));
  }

  // A task is open: a running one takes notes, an ended one takes the next request (a follow-up).
  function open() {
    const s = currentSession();
    return !!(s && state.view === 'run');
  }

  async function submit() {
    const text = ta.value.trim();
    if (!text || busy) { ta.focus(); return; }
    busy = true; send.disabled = true;
    const level = effort.value && !effort.disabled ? { effort: effort.value } : {};
    try {
      if (live()) {
        await post(`/api/sessions/${enc(state.current)}/message`, { text });
        toast('Note sent. The agent reads it before its next step.');
      } else if (open()) {
        await post(`/api/sessions/${enc(state.current)}/follow_up`, { text, ...level });
        refreshSessions();
      } else {
        await startTask({ goal: text, ...level });
      }
      ta.value = ''; grow();
    } catch (e) { fail(e); }
    finally { busy = false; send.disabled = false; }
  }

  // The picker starts from the effort the session reports; a choice of the person's stays until they send.
  function syncEffort(l, has) {
    const c = has ? runOf(state.current).ctxData : null;
    if (state.current !== effortSession) { effortSession = state.current; effortTouched = false; effort.value = ''; }
    if (!effortTouched) effort.value = EFFORTS.some(([v]) => v === c?.effort) ? c.effort : '';
    const none = c?.effort_style === 'none';
    effort.disabled = none;
    effort.title = none ? 'This model has no effort setting' : 'How hard the model thinks, from the next request on';
    effort.hidden = l;
  }

  function syncMeter() {
    const m = state.view === 'run' ? meterInfo(state.current) : null;
    meter.hidden = !m;
    if (!m) return;
    const p = Math.min(100, Math.max(0, m.pct));
    meterFill.style.width = `${p.toFixed(1)}%`;
    meter.classList.toggle('warn', m.pct >= 70 && m.pct < 90);
    meter.classList.toggle('bad', m.pct >= 90);
    meterText.textContent = `${Math.round(m.pct)}% of ${kTokens(m.limit)}`;
    meter.setAttribute('aria-label', `Context ${Math.round(m.pct)} percent full, ${count(m.used)} of ${count(m.limit)} tokens. Open the context panel`);
  }

  function update() {
    const l = live(), has = open();
    ta.placeholder = l ? 'Add a note for the agent' : has ? 'Ask for the next thing in this task' : 'Describe a task for this PC';
    ta.setAttribute('aria-label', l ? 'Note for the agent' : has ? 'Next request' : 'New task');
    send.lastChild.textContent = l ? 'Send note' : has ? 'Continue' : 'Start task';
    stop.hidden = !l; options.hidden = has; newTask.hidden = !has;
    hint.textContent = l ? 'Ctrl+Enter sends' : has ? 'Ctrl+Enter continues' : 'Ctrl+Enter starts';
    hint.title = l ? 'Sends a note to the running task' : has ? 'Adds a request to this task' : 'Starts a new task';
    context.hidden = has;
    syncEffort(l, has);
    syncMeter();
    if (!has) {
      const mode = state.info?.config?.mode || 'ask';
      context.textContent = modeLabel(mode);
    }
  }
  return { root, update, input: ta };
}

export async function stopCurrent() {
  const s = currentSession();
  if (!s || !isLive(runOf(s.id).status || s.status)) return;
  try { await post(`/api/sessions/${enc(s.id)}/stop`); toast('Stopping the run.'); refreshSessions(); }
  catch (e) { fail(e); }
}

export const focusComposer = () => el.composer?.input.focus();

// --- shared bits ---

export function skeleton(n = 8) {
  return h('div', { class: 'skeleton', 'aria-busy': 'true', 'aria-label': 'Loading' },
    Array.from({ length: n }, (_, i) => h('div', { class: 'sk-row', style: `width:${40 + ((i * 37) % 50)}%` })));
}

export function errorBox(text, retry) {
  return h('div', { class: 'error-box', role: 'alert' }, icon('alert'), h('span', null, text), retry ? button('Try again', retry, { kind: 'quiet' }) : null);
}
