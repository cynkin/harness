// The task workspace (docs/designs/app-v3.md, "Panes, Markdown and quieter states"): the header
// (name, state, actions) over a pane layout. The conversation is the main pane and always shows:
// anything waiting on the person at its top, then the thread (your requests and notes, the agent's
// answers, what it is doing now), then the composer. Steps, Technical, Files, Progress and Details
// are panes beside or below it (ui/panes.js). No new task starts here.
import { h, clear, button, duration, money, count, isLive, toMs, liveSeconds, clockTime, clip, basename } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, run as runOf, currentSession, touch, modeLabel, memo, base } from '../store.js';
import { createSelect } from '../ui/select.js';
import { createPanes } from '../ui/panes.js';
import { md } from '../ui/markdown.js';
import { openShortcuts } from '../ui/shortcuts.js';
import { post, enc } from '../api.js';
import { summarize } from '../summary.js';
import { toast, loadRun, refreshSessions, openSettings } from '../app.js';
import { confirmSheet, openPreview } from './sheets.js';
import {
  verdictOf, planOf, lastEnd, totals, act, stopCurrent, addCheckpoint, removeRun, exportRun, menuButton,
  approvalCard, questionCard, termBlock, updateBlocks, tickBlocks, refreshContext, meterInfo, kTokens, skeleton, errorBox, fail, timeOf,
} from './run.js';
import { createActivity } from './activity.js';
import { createTechnical } from './technical.js';
import { drawFiles, hasFiles } from './files.js';
import { renderHome } from './home.js';

// The side panes, and the tab names the rest of the app uses for them (state.tab, Alt+digits).
const PANES = [
  { id: 'progress', title: 'Progress', key: 'Alt+2' },
  { id: 'steps', title: 'Steps', key: 'Alt+3' },
  { id: 'files', title: 'Files', key: 'Alt+4' },
  { id: 'technical', title: 'Technical', key: 'Alt+5' },
  { id: 'details', title: 'Details', key: 'Alt+6' },
];
export const TAB_PANE = { activity: 'steps', technical: 'technical', files: 'files', progress: 'progress', details: 'details' };
const DEFAULT_LAYOUT = {
  right: { size: 360, groups: [{ tabs: ['progress', 'steps', 'files', 'details', 'technical'], active: 'progress', grow: 1 }] },
  bottom: { size: 260, groups: [] },
};
const EFFORTS = [
  ['', 'Default', 'What Settings says for this model'],
  ['off', 'Off', 'No extra thinking. Fastest and cheapest'],
  ['low', 'Low', 'A little thought before each step'],
  ['medium', 'Medium', 'Balanced. Slower, more reasoning tokens'],
  ['high', 'High', 'Thinks hardest. Slowest, costs the most'],
];
const PERSON_NOTE = /^A note from the person, sent while you work \(it may change or add to the task\):\n/;

let el = {};
let shown = null;                  // the session the workspace shows
let views = {};                    // activity, technical: built when their pane first shows
let homeGoal = null;               // a goal handed to the New task screen
let headSig = '';                  // what the header was last drawn from
let seenCtx = 0;                   // events looked at for an end or a compaction
const cardFor = new Map();         // request id -> its card, kept across redraws so a locked card stays locked
const liveTerms = new Map();       // call id -> live block shown in the thread

export function mountTask(root) {
  el.root = root;
  el.home = h('div', { class: 'nt-scroll' });
  el.head = h('header', { class: 'ws-head' });
  el.attn = h('div', { class: 'ws-attn', 'aria-live': 'polite' });
  el.thread = h('div', { class: 'thread', role: 'log', 'aria-label': 'Conversation' });
  el.scroll = h('div', { class: 'conv-scroll', onscroll: onScroll }, el.thread);
  el.jump = h('button', { class: 'jump', type: 'button', hidden: true, onclick: () => { el.scroll.scrollTop = el.scroll.scrollHeight; } }, icon('arrowDown'), h('span', null, 'Jump to latest'));
  el.dock = dock();
  el.conv = h('section', { class: 'conv', 'aria-label': 'Conversation', tabindex: '-1' }, el.attn, el.scroll, el.jump, el.dock.root);
  el.panes = createPanes({
    main: el.conv, defaults: DEFAULT_LAYOUT,
    panes: PANES.map((p) => (p.id === 'files' ? { ...p, badge: () => { const n = shown && runOf(shown).changes?.length; return n ? String(n) : ''; } } : p)),
    render: renderPane,
  });
  el.live = h('div', { class: 'sr-only', 'aria-live': 'polite', 'aria-atomic': 'true' });
  el.ws = h('section', { class: 'ws', 'aria-label': 'Task' }, el.head, el.panes.root);
  root.append(el.home, el.ws, el.live);

  let lastPlace = null;
  on(['current', 'view'], (st, keys) => { if (!keys.has('current') && base() === lastPlace) return; lastPlace = base(); render(); });
  on(['tab'], () => reveal(state.tab));
  on(['techTab'], () => views.technical?.draw());
  on(['events'], onEvents);
  on(['pending'], () => { renderAttention(); renderHead(); el.dock.update(); schedule(); });
  on(['delta'], () => { renderStream(); views.technical?.stream(); });
  on(['shell'], () => { updateBlocks(); schedule(); if (el.panes.shown().includes('technical')) views.technical?.sync(); });
  on(['sessions', 'runstatus'], () => { renderHead(); el.dock.update(); schedule(); views.activity?.syncRewind(); });
  on(['ctx'], () => { el.dock.update(); views.technical?.ctx(); el.panes.refresh('details'); });
  on(['changes'], () => { if (shown) { el.panes.refresh('files'); el.panes.rebuild(); } });
  on(['info'], () => { if (base() === 'run' && !state.current) drawHome(); });
  setInterval(tickBlocks, 1000);
  setInterval(() => { const s = currentSession(); if (s && shown && isLive(runOf(shown).status || s.status)) { renderHead(); renderNowAge(); } }, 1000);
}

/** Show a pane by the app's tab name; "overview" is the conversation itself. */
function reveal(tab) {
  if (!shown) return;
  if (!tab || tab === 'overview') { el.dock.focus(); return; }
  const id = TAB_PANE[tab];
  if (id) el.panes.reveal(id);
}

/** The New task screen, with a goal (an idea) or the saved draft. */
export function showHome(goal = '') {
  homeGoal = goal || null;
  if (base() === 'run' && !state.current) drawHome();
  else set({ current: null, view: 'run' });
}

function drawHome() {
  renderHome(el.home, homeGoal);
  homeGoal = null;
}

function render() {
  if (base() !== 'run') return;
  el.home.hidden = !!state.current;
  el.ws.hidden = !state.current;
  if (!state.current) { shown = null; el.dock.update(); return drawHome(); }
  if (shown !== state.current) {
    shown = state.current;
    views = {}; cardFor.clear(); liveTerms.clear();
    el.stream = null; el.jump.hidden = true; headSig = '';
  }
  const r = runOf(shown);
  renderHead();
  el.dock.update();
  if (r.load === 'idle' || r.load === 'loading') {
    clear(el.attn); clear(el.thread, skeleton(6)); el.panes.refresh();
    if (r.load === 'idle') loadRun(shown);
    return;
  }
  if (r.load === 'error') {
    clear(el.thread, errorBox(`This task could not be loaded. ${r.error}`, () => { r.load = 'idle'; render(); }));
    return;
  }
  seenCtx = r.events.length;
  refreshContext(shown);
  renderAttention();
  renderThread();
  el.panes.rebuild();
  // Back on a task: where it was left, else the newest message (a chat reads to the bottom).
  const y = memo.get(shown)?.scroll;
  requestAnimationFrame(() => { el.scroll.scrollTop = y != null ? y : el.scroll.scrollHeight; });
}

// --- header: name, and a state only when there is something to say ---

function renderHead() {
  if (!shown || base() !== 'run') return;
  const s = currentSession();
  const r = runOf(shown);
  const goal = s?.goal || r.events.find((e) => e.type === 'start')?.goal || 'Untitled task';
  const status = r.status || s?.status;
  const v = verdictOf(r, s);
  const started = toMs(s?.started);
  const secs = isLive(status) && started ? liveSeconds(started, status, s?.paused) : s?.seconds;
  const t = totals(r);
  const steps = t.turns ? t.steps : s?.steps;
  const facts = [
    secs != null ? duration(secs) : null,
    steps ? `${steps} step${steps === 1 ? '' : 's'}` : null,
    t.turns > 1 ? `${t.turns} turns` : null,
    started ? `started ${clockTime(started)}` : null,
  ].filter(Boolean);
  // The clock ticks every second: only the facts change then, so focus and an open menu stay put.
  const sig = JSON.stringify([shown, goal, status, v, !!(s?.folder || s?.workdir)]);
  if (sig === headSig && el.facts?.isConnected) { el.facts.textContent = facts.join('  ·  '); el.facts.hidden = !facts.length; return; }
  headSig = sig;
  const actions = [];
  if (status === 'running' || status === 'waiting') {
    actions.push(button('Pause', () => act(shown, 'pause'), { icon: 'pause', kind: 'quiet', title: 'Pause before the next step; a step under way finishes first' }));
    actions.push(button('Stop', () => stopCurrent(), { icon: 'stop', kind: 'quiet stop', 'aria-keyshortcuts': 'Control+.', title: 'Stop the run (Ctrl+.)' }));
  }
  if (status === 'paused') {
    actions.push(button('Resume', () => act(shown, 'unpause'), { icon: 'play', kind: 'primary' }));
    actions.push(button('Stop', () => stopCurrent(), { icon: 'stop', kind: 'quiet stop', 'aria-keyshortcuts': 'Control+.' }));
  }
  if (status === 'stopped') actions.push(button('Resume', () => act(shown, 'resume'), { icon: 'play', kind: 'primary' }));
  const id = shown;
  const folder = s?.folder || s?.workdir;
  actions.push(menuButton('More', [
    status ? ['Mark a checkpoint', () => addCheckpoint(id)] : null,
    folder ? ['Show the folder', () => post('/api/reveal', { path: folder }).catch(fail)] : null,
    status && !isLive(status) ? ['Export as Markdown', () => exportRun(id, 'md')] : null,
    status && !isLive(status) ? ['Export the event log (JSON)', () => exportRun(id, 'json')] : null,
    status && !isLive(status) ? ['Remove this task…', () => confirmSheet({
      title: 'Remove this task?', lines: ['Its record and event log are deleted from this PC. Files it wrote stay where they are.'],
      confirm: 'Remove', danger: true, onConfirm: () => removeRun(id),
    }), 'danger'] : null,
    '-',
    ['Reset the pane layout', () => el.panes.reset()],
    ['Keyboard shortcuts', () => openShortcuts(), '', { kbd: '?' }],
  ], { icon: 'dots', kind: 'quiet', title: 'Checkpoint, folder, export, remove, layout, help' }));
  const kind = v?.[0] || 'none';
  // A task that worked says nothing about it; one that ended badly shows the red mark (its reason
  // is in the thread); may-be-wrong, waiting and working keep their words.
  const word = ['done', 'stop'].includes(kind) ? '' : v?.[1] || '';
  clear(el.head,
    h('div', { class: 'ws-head-text' },
      h('div', { class: `ws-state k-${kind}` },
        kind !== 'done' && kind !== 'none' ? h('span', { class: 'ws-glyph', role: 'img', 'aria-label': v?.[1] || '' }, glyph(kind)) : null,
        word ? h('span', { class: 'ws-state-word' }, word) : null,
        el.facts = h('span', { class: 'ws-facts num', hidden: !facts.length }, facts.join('  ·  '))),
      h('h1', { class: 'ws-title', tabindex: '-1' }, goal)),
    h('div', { class: 'ws-actions', role: 'toolbar', 'aria-label': 'Task actions' }, actions));
  document.title = `${goal.slice(0, 60)} · cuse`;
}

function glyph(kind) {
  return icon({ need: 'shield', work: 'spark', paused: 'pause', done: 'check', unsure: 'alert', doubt: 'alert', stop: 'x' }[kind] || 'dot');
}

// --- attention: approvals and questions, fixed at the top of the conversation ---

function renderAttention() {
  if (!shown) return;
  const r = runOf(shown);
  const had = el.attn.childElementCount;
  for (const id of [...cardFor.keys()]) if (!r.pending.some((p) => p.id === id)) cardFor.delete(id);
  const cards = r.pending.map((q) => {
    if (!cardFor.has(q.id)) cardFor.set(q.id, q.kind === 'question' ? questionCard(q) : approvalCard(q));
    return cardFor.get(q.id);
  });
  clear(el.attn, cards);
  el.attn.hidden = !cards.length;
  if (cards.length > had) {
    el.attn.scrollTop = 0;
    el.live.textContent = r.pending[0].kind === 'question' ? 'The agent asked you a question.' : 'The agent is waiting for your permission.';
  }
}

// --- panes ---

function renderPane(id, body) {
  if (!shown) { clear(body); return; }
  const r = runOf(shown);
  if (r.load !== 'ready') { clear(body, skeleton(4)); return; }
  const s = currentSession();
  if (id === 'progress') clear(body, progressSection(r, s));
  else if (id === 'details') clear(body, detailsSection(r, s));
  else if (id === 'files') drawFiles(shown, body);
  else if (id === 'steps') {
    if (!views.activity) views.activity = createActivity(shown, { onInspect: inspect });
    if (body.firstChild !== views.activity.root) {
      clear(body, views.activity.root);
      // A going task opens on its newest step; a finished one reads from the top.
      const going = isLive(r.status || s?.status);
      requestAnimationFrame(() => { body.scrollTop = going ? body.scrollHeight : 0; });
    }
    views.activity.sync();
  } else if (id === 'technical') {
    if (!views.technical) views.technical = createTechnical(shown);
    if (body.firstChild !== views.technical.root) clear(body, views.technical.root);
    views.technical.draw();
  }
}

function inspect(seq) {
  el.panes.reveal('technical', { focus: false });
  requestAnimationFrame(() => views.technical?.focus(seq));
}

let atBottom = true;
function onScroll() {
  const s = el.scroll;
  atBottom = s.scrollHeight - s.scrollTop - s.clientHeight < 48;
  if (shown && runOf(shown).load === 'ready') memo.set(shown, { ...memo.get(shown), scroll: atBottom ? null : s.scrollTop });
  if (atBottom) el.jump.hidden = true;
}

function onEvents() {
  if (!shown || base() !== 'run' || state.current !== shown) return;
  const r = runOf(shown);
  if (r.load !== 'ready') { render(); return; }
  let again = false;
  for (; seenCtx < r.events.length; seenCtx++) if (['end', 'compaction'].includes(r.events[seenCtx].type)) again = true;
  if (again) refreshContext(shown); else el.dock.update();
  // Steps follows the newest entry while its pane is scrolled to the bottom.
  if (views.activity && el.panes.shown().includes('steps')) {
    const b = el.panes.body('steps');
    const follow = b.scrollHeight - b.scrollTop - b.clientHeight < 48;
    if (views.activity.sync() && follow) requestAnimationFrame(() => { b.scrollTop = b.scrollHeight; });
  } else views.activity?.sync();
  if (el.panes.shown().includes('technical')) views.technical?.sync();
  renderHead();
  schedule();
  touch('plan');
}

let queued = false;
function schedule() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => {
    queued = false;
    if (!shown || runOf(shown).load !== 'ready') return;
    renderThread();
    el.panes.refresh('progress'); el.panes.refresh('details');
  });
}

// --- the thread: your words, its answers, what it does now ---

function knownPath(r) {
  const paths = new Set([...r.events.filter((e) => e.type === 'change').flatMap((e) => e.paths || []), ...(r.artifacts || []).map((a) => a.path)]);
  return (text) => {
    const t = String(text).trim();
    if (!t || t.length > 260) return null;
    const hit = [...paths].find((p) => p === t || p.replace(/\\/g, '/').endsWith(`/${t.replace(/\\/g, '/')}`) || basename(p) === t);
    return hit ? () => openPreview(shown, hit) : null;
  };
}

function renderThread() {
  const s = currentSession();
  const r = runOf(shown);
  const v = verdictOf(r, s);
  const live = v && ['work', 'need', 'paused'].includes(v[0]);
  const onPath = knownPath(r);
  const follow = atBottom;
  const items = [];
  const ends = r.events.filter((e) => e.type === 'end');
  const lastEndEv = ends[ends.length - 1];
  for (const e of r.events) {
    if (e.type === 'start') items.push(you(e.goal || s?.goal || '', null, e));
    else if (e.type === 'user' && e.follow_up) items.push(you(e.request || e.content || '', null, e));
    else if (e.type === 'user' && e.from_person && !(e.seq <= 3 && /^Goal: /.test(e.content || ''))) items.push(you(String(e.content || '').replace(PERSON_NOTE, ''), 'note', e));
    else if (e.type === 'end') items.push(e === lastEndEv && !live ? outcome(r, s, v, e, onPath) : answerOf(e, onPath));
  }
  if (live) items.push(nowSection(r, s, v));
  clear(el.thread, items);
  renderStream();
  if (follow) el.scroll.scrollTop = el.scroll.scrollHeight;
}

function you(text, kind, e) {
  return h('article', { class: `msg you${kind ? ` ${kind}` : ''}` },
    h('div', { class: 'msg-who' }, kind === 'note' ? 'Your note' : 'You', h('span', { class: 'msg-time num' }, timeOf(e))),
    h('div', { class: 'msg-text md' }, md(text)));
}

/** An earlier turn's answer. A doubted or unconfirmed one keeps its amber mark. */
function answerOf(e, onPath) {
  const unsure = e.status === 'doubted' || (e.status === 'done' && e.verified !== 'yes');
  const bad = e.status !== 'done' && e.status !== 'doubted';
  return h('article', { class: `msg agent${unsure ? ' unconfirmed' : ''}${bad ? ' bad' : ''}` },
    h('div', { class: 'msg-who' }, 'cuse', unsure ? h('span', { class: 'msg-flag' }, icon('alert'), 'May be wrong') : null, h('span', { class: 'msg-time num' }, timeOf(e))),
    e.answer ? h('div', { class: 'msg-text md' }, md(e.answer, { onPath })) : e.error ? h('p', { class: 'msg-text' }, clip(e.error.split('\n')[0], 300)) : h('p', { class: 'muted' }, 'No answer.'));
}

function outcome(r, s, v, end, onPath) {
  const kind = v?.[0] || 'stop';
  const status = r.status || s?.status;
  const reason = kind === 'doubt' ? v[2] : '';
  const next = [];
  if (kind === 'unsure') next.push(button('Ask it to verify', () => el.dock.draft('Check your answer against the goal, step by step, and show the evidence for each part.'), { icon: 'check', kind: 'primary' }));
  else if (kind === 'doubt') next.push(button('Ask it to fix this', () => el.dock.draft(`An independent check did not confirm the result:\n${reason}\nFix this, then verify the result again.`), { icon: 'send', kind: 'primary' }));
  else if (status === 'stopped') next.push(button('Resume', () => act(shown, 'resume'), { icon: 'play', kind: 'primary' }));
  else if (status === 'out_of_budget') next.push(button('Continue with more', () => el.dock.draft('Carry on from where you stopped and finish the goal.'), { icon: 'send', kind: 'primary' }),
    button('Change the limits', () => openSettings('limits'), { icon: 'settings', kind: 'quiet' }));
  else if (kind === 'stop') next.push(button('See the technical log', () => { set({ techTab: 'steps' }); el.panes.reveal('technical'); }, { icon: 'terminal', kind: 'quiet' }));
  const unsure = kind === 'unsure' || kind === 'doubt';
  return h('article', { class: `msg agent outcome k-${kind}${unsure ? ' unconfirmed' : ''}` },
    h('div', { class: 'msg-who' }, 'cuse', h('span', { class: 'msg-time num' }, timeOf(end))),
    // May be wrong: the large mark and the reasons stay; this is what tells the person to look.
    unsure ? h('div', { class: 'verdict' }, h('span', { class: 'verdict-glyph', 'aria-hidden': 'true' }, glyph(kind)), h('p', { class: 'verdict-word' }, v[1])) : null,
    unsure ? h('p', { class: 'verdict-why' }, kind === 'doubt' ? 'Not confirmed by the check:' : v[2]) : null,
    kind === 'doubt' ? h('ul', { class: 'verdict-reasons' }, reason.split('\n').map((x) => x.trim()).filter(Boolean).map((x) => h('li', null, x))) : null,
    // Ended badly: one line saying why, in red.
    kind === 'stop' ? h('p', { class: 'ended-why' }, icon('x'), h('span', null, v[2] || v[1])) : null,
    end?.answer ? h('div', { class: 'msg-text md' }, md(end.answer, { onPath })) : null,
    end?.error && kind === 'stop' && end.error.trim().includes('\n') ? h('pre', { class: 'answer-error mono' }, end.error) : null,
    !end?.answer && !end?.error && kind !== 'stop' ? h('p', { class: 'muted' }, 'The run ended without an answer.') : null,
    next.length ? h('div', { class: 'next-row' }, next) : null);
}

function lastAction(r) {
  for (let i = r.events.length - 1; i >= 0; i--) {
    const e = r.events[i];
    if (e.type === 'tool' && e.name !== 'update_plan' && e.name !== 'finish') return e;
  }
  return null;
}

function nowSection(r, s, v) {
  const plan = planOf(shown);
  const i = plan ? plan.findIndex((x) => x.status === 'in_progress') : -1;
  const steps = r.events.filter((e) => e.type === 'tool' && e.name !== 'finish').length;
  const last = lastAction(r);
  el.stream = h('blockquote', { class: 'now-voice', hidden: true, 'aria-hidden': 'true' });
  el.nowAge = h('span', { class: 'now-age num' });
  // A command running now gets its terminal here; finished ones live in Technical.
  const running = [...r.shells].filter(([, sh]) => !sh.done);
  for (const call of [...liveTerms.keys()]) if (!running.some(([c]) => c === call)) liveTerms.delete(call);
  const terms = running.map(([call, sh]) => {
    if (!liveTerms.has(call)) liveTerms.set(call, termBlock({ sid: shown, call, shell: sh }));
    return liveTerms.get(call).root;
  });
  const lead = v[0] === 'need' ? 'Waiting for your answer above' : v[0] === 'paused' ? 'Paused' : 'Working on';
  const out = h('article', { class: `msg agent now k-${v[0]}`, 'aria-label': 'What it is doing now' },
    h('div', { class: 'msg-who' }, 'cuse', h('span', { class: 'now-lead' }, lead)),
    i >= 0
      ? h('p', { class: 'now-step' }, h('span', { class: 'now-n num' }, `${i + 1}/${plan.length}`), h('span', null, plan[i].text))
      : h('p', { class: 'now-step' }, h('span', { class: 'now-n num' }, String(steps + 1)), h('span', null, v[0] === 'need' ? v[2] : 'Next step')),
    v[0] === 'paused' ? h('p', { class: 'now-sub' }, v[2]) : null,
    last ? h('p', { class: 'now-last' }, icon(summarize(last.name, last.args, last.content, last.data).icon), h('span', null, summarize(last.name, last.args, last.content, last.data).text), el.nowAge) : null,
    el.stream,
    terms.length ? h('div', { class: 'now-terms' }, terms) : null);
  el.nowLast = last;
  renderNowAge();
  return out;
}

function renderNowAge() {
  if (!el.nowAge || !el.nowLast?.t || !el.nowAge.isConnected) return;
  const ago = Math.max(0, (Date.now() - toMs(el.nowLast.t)) / 1000);
  el.nowAge.textContent = ago < 3600 ? `${duration(ago)} ago` : clockTime(toMs(el.nowLast.t));
}

// The live reply as it streams, in the agent's voice; the logged reply replaces it.
function renderStream() {
  if (!el.stream || !shown || !el.stream.isConnected) return;
  const s = runOf(shown).stream;
  const text = s && (s.tool ? `Calling ${s.tool}` : (s.text || s.reasoning).trim());
  el.stream.hidden = !text;
  const tail = text && text.length > 400 ? `…${text.slice(-400).replace(/^\S*\s/, '')}` : (text || '');
  if (el.stream.textContent !== tail) el.stream.textContent = tail;
  el.stream.classList.toggle('thinking', !!(s && !s.text && !s.tool));
}

// --- Progress and Details panes ---

function progressSection(r, s) {
  const plan = planOf(shown);
  const ended = !isLive(r.status || s?.status);
  if (!plan) {
    const steps = r.events.filter((e) => e.type === 'tool' && e.name !== 'finish').length;
    return h('section', { class: 'prog', 'aria-label': 'Progress' },
      h('p', { class: 'muted small' }, steps ? `No plan was written. ${steps} action${steps === 1 ? '' : 's'} so far.` : 'No plan yet. The agent writes one as its first step.'));
  }
  const norm = (st) => (st === 'completed' ? 'done' : st);
  const done = plan.filter((x) => norm(x.status) === 'done').length;
  return h('section', { class: 'prog', 'aria-label': 'Progress' },
    h('div', { class: 'prog-head' }, h('span', { class: 'prog-n num' }, `${done} of ${plan.length}`)),
    h('div', { class: 'prog-bar', role: 'progressbar', 'aria-label': 'Plan steps done', 'aria-valuemin': '0', 'aria-valuemax': String(plan.length), 'aria-valuenow': String(done) },
      h('span', { style: `width:${plan.length ? (done / plan.length * 100).toFixed(1) : 0}%` })),
    h('ol', { class: 'plan' }, plan.map((x) => {
      // A task that has ended has no step in progress: the one it was on is left unfinished.
      const st = ended && norm(x.status) === 'in_progress' ? 'unfinished' : norm(x.status);
      return h('li', { class: `plan-step ${st}` },
        h('span', { class: 'plan-mark', role: 'img', 'aria-label': st === 'done' ? 'Done' : st === 'in_progress' ? 'In progress' : st === 'unfinished' ? 'Not finished' : 'Not started' }, st === 'done' ? icon('check') : null),
        h('span', null, x.text || ''));
    })));
}

function detailsSection(r, s) {
  const t = totals(r);
  const cost = t.turns ? t.cost : s?.cost;
  const changed = new Set(r.events.filter((e) => e.type === 'change').flatMap((e) => e.paths || [])).size;
  const folder = s?.workdir || s?.folder;
  const model = s?.model || [...r.events].reverse().find((e) => e.type === 'assistant' && e.model)?.model || '';
  const m = meterInfo(shown);
  const row = (k, v) => h('div', { class: 'gl-row' }, h('dt', null, k), h('dd', null, v));
  return h('section', { class: 'glance', 'aria-label': 'Details' },
    h('dl', null,
      cost != null ? row('Cost', button(money(cost), () => { set({ techTab: 'usage' }); el.panes.reveal('technical'); }, { kind: 'link num', title: 'Tokens and cost, turn by turn' })) : null,
      m ? row('Context', meter(m)) : null,
      model ? row('Model', h('span', { class: 'mono gl-model', title: model }, model)) : null,
      row('Mode', button(modeLabel(s?.mode || state.info?.config?.mode), () => openSettings('permissions'), { kind: 'link', title: 'What each mode allows, in Settings' })),
      changed ? row('Files changed', button(`${changed} file${changed === 1 ? '' : 's'}`, () => el.panes.reveal('files'), { kind: 'link' })) : null,
      folder ? row('Folder', button(clip(folder.split(/[\\/]/).filter(Boolean).pop() || folder, 28), () => post('/api/reveal', { path: s.folder || folder }).catch(fail), { kind: 'link', title: folder })) : null));
}

// The context instrument: a scale with quarter ticks, the 70 and 90 per cent marks, the reading.
function meter(m) {
  const p = Math.min(100, Math.max(0, m.pct));
  return h('button', {
    class: `ctx-meter${m.pct >= 90 ? ' bad' : m.pct >= 70 ? ' warn' : ''}`, type: 'button', title: 'How full the context is. Opens the context view',
    'aria-label': `Context ${Math.round(m.pct)} percent full, ${count(m.used)} of ${count(m.limit)} tokens. Open the context view`,
    onclick: () => { set({ techTab: 'context' }); el.panes.reveal('technical'); },
  },
  h('span', { class: 'ctx-meter-bar', 'aria-hidden': 'true' }, h('span', { class: 'ctx-meter-fill', style: `width:${p.toFixed(1)}%` }),
    [25, 50, 75].map((x) => h('i', { class: 'ctx-tick', style: `left:${x}%` })),
    h('i', { class: 'ctx-mark warn', style: 'left:70%' }), h('i', { class: 'ctx-mark bad', style: 'left:90%' })),
  h('span', { class: 'ctx-meter-text' }, h('b', { class: 'num' }, `${Math.round(m.pct)}%`), h('span', null, ` of ${kTokens(m.limit)}`)));
}

// --- the composer: a note to a running task, or the next request in this task ---

function dock() {
  const ta = h('textarea', { class: 'dock-input', rows: 2, id: 'composer-continue' });
  const effort = createSelect('Effort for the next request', EFFORTS, '', { cls: 'effort-pick quiet-pick', prefix: 'Effort' });
  let effortSession = null, effortTouched = false;
  effort.addEventListener('change', () => { effortTouched = true; });
  const mode = h('button', { class: 'dock-mode', type: 'button', onclick: () => openSettings('permissions'), title: 'What each mode allows, in Settings' });
  // The send button is there only when there is something to send.
  const send = button('Continue', () => submit(), { kind: 'primary', icon: 'send', 'aria-keyshortcuts': 'Control+Enter' });
  const root = h('div', { class: 'dock', role: 'region', 'aria-label': 'Write to this task' },
    h('div', { class: 'dock-box' }, h('div', { class: 'dock-field' }, ta), send),
    h('div', { class: 'dock-under' }, effort, mode));
  const grow = () => { ta.style.height = 'auto'; ta.style.height = `${Math.min(ta.scrollHeight + 2, 220)}px`; };
  const sync = () => { send.hidden = !ta.value.trim(); };
  ta.addEventListener('input', () => { grow(); sync(); });
  ta.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); submit(); }
    else if (ev.key === 'Escape' && !ev.isComposing) { ev.preventDefault(); ta.blur(); }   // Esc leaves the field; the text stays
  });
  let busy = false;
  const live = () => { const s = currentSession(); return !!(s && isLive(runOf(s.id).status || s.status)); };

  async function submit() {
    const text = ta.value.trim();
    if (!text || busy || !state.current) { ta.focus(); return; }
    busy = true; send.disabled = true;
    const level = effort.value && !effort.disabled ? { effort: effort.value } : {};
    try {
      if (live()) {
        await post(`/api/sessions/${enc(state.current)}/message`, { text });
        toast('Note sent. The agent reads it before its next step.');
      } else {
        await post(`/api/sessions/${enc(state.current)}/follow_up`, { text, ...level });
        refreshSessions();
      }
      ta.value = ''; grow(); sync();
      atBottom = true;
    } catch (e) { fail(e); }
    finally { busy = false; send.disabled = false; }
  }

  // The picker starts from the effort the session reports; a choice of the person's stays until they send.
  function syncEffort(l) {
    const c = state.current ? runOf(state.current).ctxData : null;
    if (state.current !== effortSession) { effortSession = state.current; effortTouched = false; effort.value = ''; }
    if (!effortTouched) effort.value = EFFORTS.some(([v]) => v === c?.effort) ? c.effort : '';
    const none = c?.effort_style === 'none';
    effort.disabled = none;
    effort.title = none ? 'This model has no effort setting' : 'How hard the model thinks, from the next request on';
    effort.hidden = l;
  }

  function update() {
    root.hidden = !state.current || base() !== 'run';
    if (root.hidden) return;
    const l = live();
    const s = currentSession();
    const turns = runOf(state.current).events.filter((e) => e.type === 'end').length;
    root.classList.toggle('is-live', l);
    ta.placeholder = l ? 'A note for the agent: it reads it before its next step' : `Ask for the next thing in this task (turn ${turns + 1}, same folder)`;
    ta.setAttribute('aria-label', l ? 'Note for the agent' : 'Next request in this task');
    send.lastChild.textContent = l ? 'Send note' : 'Continue';
    // While the run waits on the person, the answer above is the one primary action.
    send.classList.toggle('primary', !runOf(state.current).pending.length);
    send.title = l ? 'Send the note (Ctrl+Enter)' : 'Continue this task (Ctrl+Enter)';
    mode.textContent = modeLabel(s?.mode || state.info?.config?.mode);
    syncEffort(l);
    sync();
  }

  return {
    root, update, input: ta,
    focus() { ta.focus(); },
    draft(text) { ta.value = text; grow(); sync(); ta.focus(); ta.setSelectionRange(text.length, text.length); },
  };
}

export const focusComposer = () => (state.current ? el.dock?.focus() : document.getElementById('composer')?.focus());
export { stopCurrent };
