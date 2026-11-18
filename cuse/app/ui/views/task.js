// The task workspace (docs/designs/app-v3.md): a header that binds the task's name and state,
// an attention area for anything waiting on the person (on every tab), then Overview, Activity,
// Technical and Files as tabs, and a dock that continues this task. No new task starts here.
import { h, clear, button, duration, money, count, prose, isLive, toMs, liveSeconds, clockTime, clip } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, run as runOf, currentSession, touch, modeLabel, memo } from '../store.js';
import { createSelect } from '../ui/select.js';
import { openShortcuts } from '../ui/shortcuts.js';
import { post, enc } from '../api.js';
import { summarize } from '../summary.js';
import { toast, openNewTask, loadRun, refreshSessions, openSettings } from '../app.js';
import { confirmSheet } from './sheets.js';
import {
  verdictOf, planOf, lastEnd, totals, firstLine, act, stopCurrent, addCheckpoint, removeRun, exportRun, menuButton,
  approvalCard, questionCard, termBlock, updateBlocks, tickBlocks, refreshContext, meterInfo, kTokens, skeleton, errorBox, fail,
} from './run.js';
import { createActivity } from './activity.js';
import { createTechnical } from './technical.js';
import { drawFiles, hasFiles } from './files.js';
import { renderHome } from './home.js';

const TABS = [['overview', 'Overview'], ['activity', 'Activity'], ['technical', 'Technical'], ['files', 'Files']];
const EFFORTS = [
  ['', 'Default', 'What Settings says for this model'],
  ['off', 'Off', 'No extra thinking. Fastest and cheapest'],
  ['low', 'Low', 'A little thought before each step'],
  ['medium', 'Medium', 'Balanced. Slower, more reasoning tokens'],
  ['high', 'High', 'Thinks hardest. Slowest, costs the most'],
];

let el = {};
let shown = null;                  // the session the workspace shows
let views = {};                    // activity, technical: built on first sight of their tab
let homeGoal = null;               // a goal handed to the New task screen
let headSig = '';                  // what the header was last drawn from
let seenCtx = 0;                   // events looked at for an end or a compaction
const cardFor = new Map();         // request id -> its card, kept across redraws so a locked card stays locked
const liveTerms = new Map();       // call id -> live block shown in the overview

export function mountTask(root) {
  el.root = root;
  el.home = h('div', { class: 'nt-scroll' });
  el.head = h('header', { class: 'ws-head' });
  el.attn = h('div', { class: 'ws-attn', 'aria-live': 'polite' });
  el.tabs = h('div', { class: 'ws-tabs', role: 'tablist', 'aria-label': 'Views of this task' });
  el.panel = h('div', { class: 'ws-panel', role: 'tabpanel' });
  el.scroll = h('div', { class: 'ws-scroll', onscroll: onScroll }, el.attn, el.tabs, el.panel);
  el.jump = h('button', { class: 'jump', type: 'button', hidden: true, onclick: () => { el.scroll.scrollTop = el.scroll.scrollHeight; } }, icon('arrowDown'), h('span', null, 'Jump to latest'));
  el.dock = dock();
  el.live = h('div', { class: 'sr-only', 'aria-live': 'polite', 'aria-atomic': 'true' });
  el.ws = h('section', { class: 'ws', 'aria-label': 'Task' }, el.head, el.scroll, el.jump, el.dock.root);
  root.append(el.home, el.ws, el.live);
  el.tabs.addEventListener('keydown', tabKeys);

  on(['current', 'view'], render);
  on(['tab'], () => {
    const m = shown && memo.get(shown);
    if (shown && m?.tab !== state.tab) memo.set(shown, { tab: state.tab, scroll: 0 });
    showTab();
  });
  on(['techTab'], () => { if (state.tab === 'technical') views.technical?.draw(); });
  on(['events'], onEvents);
  on(['pending'], () => { renderAttention(); renderHead(); el.dock.update(); schedule(); });
  on(['delta'], () => { renderStream(); views.technical?.stream(); });
  on(['shell'], () => { updateBlocks(); schedule(); if (state.tab === 'technical') views.technical?.sync(); });
  on(['sessions', 'runstatus'], () => { renderHead(); el.dock.update(); schedule(); views.activity?.syncRewind(); });
  on(['ctx'], () => { el.dock.update(); views.technical?.ctx(); });
  on(['changes'], () => { if (state.tab === 'files' && shown) drawFiles(shown, el.panel); renderTabs(); });
  on(['info'], () => { if (state.view === 'run' && !state.current) drawHome(); });
  setInterval(tickBlocks, 1000);
  setInterval(() => { const s = currentSession(); if (s && shown && isLive(runOf(shown).status || s.status)) { renderHead(); if (state.tab === 'overview') renderNowAge(); } }, 1000);
}

/** The New task screen, with a goal (Run again, an idea) or the saved draft. */
export function showHome(goal = '') {
  homeGoal = goal || null;
  if (state.view === 'run' && !state.current) drawHome();
  else set({ current: null, view: 'run' });
}

function drawHome() {
  renderHome(el.home, homeGoal);
  homeGoal = null;
}

function render() {
  if (state.view !== 'run') return;
  el.home.hidden = !!state.current;
  el.ws.hidden = !state.current;
  if (!state.current) { shown = null; el.dock.update(); return drawHome(); }
  if (shown !== state.current) {
    shown = state.current;
    views = {}; cardFor.clear(); liveTerms.clear();
    el.stream = null; el.jump.hidden = true;
    if (!TABS.some(([k]) => k === state.tab)) state.tab = 'overview';
  }
  const r = runOf(shown);
  renderHead();
  renderTabs();
  el.dock.update();
  if (r.load === 'idle' || r.load === 'loading') {
    clear(el.attn); clear(el.panel, skeleton(8));
    if (r.load === 'idle') loadRun(shown);
    return;
  }
  if (r.load === 'error') {
    clear(el.panel, errorBox(`This task could not be loaded. ${r.error}`, () => { r.load = 'idle'; render(); }));
    return;
  }
  seenCtx = r.events.length;
  refreshContext(shown);
  renderAttention();
  showTab();
  // Back on a task: the place it was left at (unless something now waits on the person, shown at the top).
  const y = r.pending.length ? 0 : memo.get(shown)?.scroll || 0;
  el.scroll.scrollTop = 0;
  if (y) requestAnimationFrame(() => { el.scroll.scrollTop = y; });
}

// --- header: name and state together ---

function renderHead() {
  if (!shown || state.view !== 'run') return;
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
  if (status && !isLive(status)) actions.push(button('Run again', () => openNewTask(goal), { icon: 'play', kind: 'quiet' }));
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
    ['Keyboard shortcuts', () => openShortcuts(), '', { kbd: '?' }],
  ], { icon: 'dots', kind: 'quiet', title: 'Checkpoint, folder, export, remove, help' }));
  const kind = v?.[0] || 'none';
  clear(el.head,
    h('div', { class: 'ws-head-text' },
      h('div', { class: `ws-state k-${kind}` }, h('span', { class: 'ws-glyph', 'aria-hidden': 'true' }, glyph(kind)), h('span', { class: 'ws-state-word' }, v?.[1] || ''),
        el.facts = h('span', { class: 'ws-facts num', hidden: !facts.length }, facts.join('  ·  '))),
      h('h1', { class: 'ws-title', tabindex: '-1' }, goal)),
    h('div', { class: 'ws-actions', role: 'toolbar', 'aria-label': 'Task actions' }, actions));
  document.title = `${goal.slice(0, 60)} · cuse`;
}

function glyph(kind) {
  return icon({ need: 'shield', work: 'spark', paused: 'pause', done: 'check', unsure: 'alert', doubt: 'alert', stop: 'x' }[kind] || 'dot');
}

// --- attention: approvals and questions, above the tabs ---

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
    el.scroll.scrollTop = 0;     // a new request is the first thing in sight, whatever tab is open
    el.live.textContent = r.pending[0].kind === 'question' ? 'The agent asked you a question.' : 'The agent is waiting for your permission.';
  }
}

// --- tabs ---

function renderTabs() {
  if (!shown) return;
  const r = runOf(shown);
  const files = hasFiles(r);
  if (state.tab === 'files' && !files && r.load === 'ready' && r.artifacts && !r.artifacts.length) state.tab = 'overview';
  const tabs = TABS.filter(([k]) => k !== 'files' || files || state.tab === 'files');
  clear(el.tabs, tabs.map(([k, label], i) => h('button', {
    class: `ws-tab${state.tab === k ? ' on' : ''}`, type: 'button', role: 'tab', id: `tab-${k}`, dataset: { tab: k },
    'aria-selected': String(state.tab === k), tabindex: state.tab === k ? '0' : '-1', 'aria-keyshortcuts': `Alt+${i + 1}`,
    onclick: () => set({ tab: k }),
  }, label, k === 'files' && r.changes?.length ? h('span', { class: 'ws-tab-n num' }, String(r.changes.length)) : null)));
  el.panel.setAttribute('aria-labelledby', `tab-${state.tab}`);
}

function tabKeys(ev) {
  if (ev.key !== 'ArrowRight' && ev.key !== 'ArrowLeft') return;
  const keys = [...el.tabs.querySelectorAll('[role=tab]')].map((b) => b.dataset.tab);
  const i = keys.indexOf(state.tab);
  const n = keys[(i + (ev.key === 'ArrowRight' ? 1 : keys.length - 1)) % keys.length];
  set({ tab: n });
  requestAnimationFrame(() => el.tabs.querySelector(`[data-tab="${n}"]`)?.focus());
}

function showTab() {
  if (!shown || state.view !== 'run') return;
  const r = runOf(shown);
  if (r.load !== 'ready') return;
  renderTabs();
  el.panel.dataset.tab = state.tab;
  el.jump.hidden = true;
  if (state.tab !== 'activity') el.scroll.scrollTop = 0;
  if (state.tab === 'overview') return renderOverview();
  if (state.tab === 'activity') {
    if (!views.activity) views.activity = createActivity(shown, { onInspect: inspect });
    clear(el.panel, views.activity.root);
    views.activity.sync();
    // A going task opens on its newest entry; a finished one reads from the top.
    const going = isLive(r.status || currentSession()?.status);
    requestAnimationFrame(() => { el.scroll.scrollTop = going ? el.scroll.scrollHeight : 0; });
    return;
  }
  if (state.tab === 'technical') {
    if (!views.technical) views.technical = createTechnical(shown);
    clear(el.panel, views.technical.root);
    views.technical.draw();
    return;
  }
  if (state.tab === 'files') { clear(el.panel); drawFiles(shown, el.panel); }
}

function inspect(seq) {
  set({ tab: 'technical' });
  requestAnimationFrame(() => views.technical?.focus(seq));
}

let atBottom = true;
function onScroll() {
  const s = el.scroll;
  atBottom = s.scrollHeight - s.scrollTop - s.clientHeight < 48;
  if (shown && runOf(shown).load === 'ready') memo.set(shown, { tab: state.tab, ...memo.get(shown), scroll: s.scrollTop });
  if (atBottom) el.jump.hidden = true;
}

function onEvents() {
  if (!shown || state.view !== 'run' || state.current !== shown) return;
  const r = runOf(shown);
  if (r.load !== 'ready') { render(); return; }
  let again = false;
  for (; seenCtx < r.events.length; seenCtx++) if (['end', 'compaction'].includes(r.events[seenCtx].type)) again = true;
  if (again) refreshContext(shown); else el.dock.update();
  const follow = atBottom;
  const added = views.activity?.sync() || 0;
  if (state.tab === 'activity' && added) {
    if (follow) requestAnimationFrame(() => { el.scroll.scrollTop = el.scroll.scrollHeight; });
    else { el.jump.hidden = false; }
  }
  if (state.tab === 'technical') views.technical?.sync();
  renderHead();
  schedule();
  touch('plan');
}

// --- Overview: the outcome or what it is doing now, progress, and the facts ---

let queued = false;
function schedule() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => { queued = false; if (state.tab === 'overview' && shown && runOf(shown).load === 'ready') renderOverview(); else renderTabs(); });
}

function renderOverview() {
  const s = currentSession();
  const r = runOf(shown);
  const v = verdictOf(r, s);
  const live = v && ['work', 'need', 'paused'].includes(v[0]);
  const keepY = el.scroll.scrollTop;
  clear(el.panel, h('div', { class: 'ov' },
    h('div', { class: 'ov-main' }, live ? nowSection(r, s, v) : outcomeSection(r, s, v)),
    h('aside', { class: 'ov-side', 'aria-label': 'Progress and facts' }, progressSection(r, s), glanceSection(r, s))));
  el.scroll.scrollTop = keepY;
  renderStream();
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
  const recent = r.events.filter((e) => e.type === 'tool' && !['finish', 'update_plan'].includes(e.name)).slice(-4).reverse();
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
  const out = h('section', { class: `now k-${v[0]}`, 'aria-label': 'What it is doing now' },
    h('h2', { class: 'sec-h' }, 'Now'),
    h('p', { class: 'now-lead' }, lead),
    i >= 0
      ? h('p', { class: 'now-step' }, h('span', { class: 'now-n num' }, `${i + 1}/${plan.length}`), h('span', null, plan[i].text))
      : h('p', { class: 'now-step' }, h('span', { class: 'now-n num' }, String(steps + 1)), h('span', null, v[0] === 'need' ? v[2] : 'Next step')),
    v[0] === 'paused' ? h('p', { class: 'now-sub' }, v[2]) : null,
    last ? h('p', { class: 'now-last' }, h('span', { class: 'now-k' }, 'Last action'), icon(summarize(last.name, last.args, last.content, last.data).icon), h('span', null, summarize(last.name, last.args, last.content, last.data).text), el.nowAge) : null,
    el.stream,
    terms.length ? h('div', { class: 'now-terms' }, terms) : null,
    recent.length > 1 ? h('div', { class: 'now-recent' },
      h('h3', { class: 'sec-h small' }, 'Just before'),
      h('ol', null, recent.slice(1).map((e) => { const x = summarize(e.name, e.args, e.content, e.data); return h('li', { class: e.ok === false ? 'bad' : '' }, icon(e.ok === false ? 'alert' : x.icon), h('span', { class: 'ell' }, x.text)); })),
      button('All activity', () => set({ tab: 'activity' }), { kind: 'link', icon: 'chevronRight' })) : null);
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

function outcomeSection(r, s, v) {
  const end = lastEnd(r);
  const kind = v?.[0] || 'stop';
  const turns = r.events.filter((e) => e.type === 'end').length;
  const hasChanges = r.events.some((e) => e.type === 'change') || hasFiles(r);
  const status = r.status || s?.status;
  const goal = s?.goal || '';
  const reason = kind === 'doubt' ? v[2] : '';
  const next = [];
  const toFiles = hasChanges ? button('Review the files', () => set({ tab: 'files' }), { icon: 'file', kind: 'quiet' }) : null;
  const toActivity = button('Review what it did', () => set({ tab: 'activity' }), { icon: 'list', kind: 'quiet' });
  if (kind === 'done') {
    next.push(button('Continue this task', () => el.dock.focus(), { icon: 'send', kind: 'primary' }), toFiles, button('Run again', () => openNewTask(goal), { icon: 'play', kind: 'quiet' }));
  } else if (kind === 'unsure') {
    next.push(button('Ask it to verify', () => el.dock.draft('Check your answer against the goal, step by step, and show the evidence for each part.'), { icon: 'check', kind: 'primary' }), toFiles, toActivity);
  } else if (kind === 'doubt') {
    next.push(button('Ask it to fix this', () => el.dock.draft(`An independent check did not confirm the result:\n${reason}\nFix this, then verify the result again.`), { icon: 'send', kind: 'primary' }), toFiles, toActivity,
      button('Run again', () => openNewTask(goal), { icon: 'play', kind: 'quiet' }));
  } else if (status === 'stopped') {
    next.push(button('Resume', () => act(shown, 'resume'), { icon: 'play', kind: 'primary' }), toActivity, button('Run again', () => openNewTask(goal), { icon: 'play', kind: 'quiet' }));
  } else if (status === 'out_of_budget') {
    next.push(button('Continue with more', () => el.dock.draft('Carry on from where you stopped and finish the goal.'), { icon: 'send', kind: 'primary' }),
      button('Change the limits', () => openSettings('limits'), { icon: 'settings', kind: 'quiet' }), toActivity);
  } else {
    next.push(button('Run again', () => openNewTask(goal), { icon: 'play', kind: 'primary' }),
      button('Continue with a note', () => el.dock.focus(), { icon: 'send', kind: 'quiet' }),
      button('See the technical log', () => set({ tab: 'technical', techTab: 'steps' }), { icon: 'terminal', kind: 'quiet' }));
  }
  const answerLabel = kind === 'done' ? 'Result' : kind === 'stop' ? 'Last thing it said' : 'The answer it gave (not confirmed)';
  return h('section', { class: `outcome k-${kind}`, 'aria-label': 'Outcome' },
    h('h2', { class: 'sec-h' }, turns > 1 ? `Outcome of turn ${turns}` : 'Outcome'),
    h('div', { class: 'verdict' }, h('span', { class: 'verdict-glyph', 'aria-hidden': 'true' }, glyph(kind)), h('p', { class: 'verdict-word' }, v?.[1] || 'Ended')),
    h('p', { class: 'verdict-why' }, kind === 'doubt' ? 'Not confirmed by the check:' : v?.[2] || ''),
    kind === 'doubt' ? h('ul', { class: 'verdict-reasons' }, reason.split('\n').map((x) => x.trim()).filter(Boolean).map((x) => h('li', null, x))) : null,
    end?.answer ? h('div', { class: `answer${kind === 'done' ? '' : ' unconfirmed'}` }, h('h3', { class: 'answer-k' }, answerLabel), h('div', { class: 'answer-text' }, prose(end.answer))) : null,
    end?.error && kind === 'stop' && end.error.trim().includes('\n') ? h('pre', { class: 'answer-error mono' }, end.error) : null,
    !end?.answer && !end?.error ? h('p', { class: 'muted' }, 'The run ended without an answer.') : null,
    h('div', { class: 'next' }, h('h3', { class: 'next-k' }, 'What you can do'), h('div', { class: 'next-row' }, next.filter(Boolean))),
    turns > 1 ? h('p', { class: 'ov-note' }, `This task has ${turns} turns. `, button('Earlier turns are in Activity', () => set({ tab: 'activity' }), { kind: 'link' })) : null);
}

function progressSection(r, s) {
  const plan = planOf(shown);
  const ended = !isLive(r.status || s?.status);
  if (!plan) {
    const steps = r.events.filter((e) => e.type === 'tool' && e.name !== 'finish').length;
    return h('section', { class: 'prog', 'aria-label': 'Progress' }, h('h2', { class: 'sec-h' }, 'Progress'),
      h('p', { class: 'muted small' }, steps ? `No plan was written. ${steps} action${steps === 1 ? '' : 's'} so far.` : 'No plan yet. The agent writes one as its first step.'));
  }
  const norm = (st) => (st === 'completed' ? 'done' : st);
  const done = plan.filter((x) => norm(x.status) === 'done').length;
  return h('section', { class: 'prog', 'aria-label': 'Progress' },
    h('div', { class: 'prog-head' }, h('h2', { class: 'sec-h' }, 'Progress'), h('span', { class: 'prog-n num' }, `${done} of ${plan.length}`)),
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

function glanceSection(r, s) {
  const t = totals(r);
  const status = r.status || s?.status;
  const secs = isLive(status) && s?.started ? liveSeconds(s.started, status, s.paused) : s?.seconds;
  const cost = t.turns ? t.cost : s?.cost;
  const changed = new Set(r.events.filter((e) => e.type === 'change').flatMap((e) => e.paths || [])).size;
  const folder = s?.workdir || s?.folder;
  const model = s?.model || [...r.events].reverse().find((e) => e.type === 'assistant' && e.model)?.model || '';
  const row = (k, v) => h('div', { class: 'gl-row' }, h('dt', null, k), h('dd', null, v));
  return h('section', { class: 'glance', 'aria-label': 'At a glance' },
    h('h2', { class: 'sec-h' }, 'At a glance'),
    h('dl', null,
      row('Time', h('span', { class: 'num' }, duration(secs) || '—')),
      row('Steps', h('span', { class: 'num' }, String((t.turns ? t.steps : s?.steps) ?? '—'))),
      cost != null ? row('Cost', button(money(cost), () => set({ tab: 'technical', techTab: 'usage' }), { kind: 'link num', title: 'Tokens and cost, turn by turn' })) : null,
      model ? row('Model', h('span', { class: 'mono gl-model', title: model }, model)) : null,
      row('Mode', button(modeLabel(s?.mode || state.info?.config?.mode), () => openSettings('permissions'), { kind: 'link', title: 'What each mode allows, in Settings' })),
      changed ? row('Files changed', button(`${changed} file${changed === 1 ? '' : 's'}`, () => set({ tab: 'files' }), { kind: 'link' })) : null,
      folder ? row('Folder', button(clip(folder.split(/[\\/]/).filter(Boolean).pop() || folder, 28), () => post('/api/reveal', { path: s.folder || folder }).catch(fail), { kind: 'link', title: folder })) : null),
    button('Usage and context', () => set({ tab: 'technical', techTab: 'usage' }), { kind: 'link', icon: 'gauge' }));
}

// --- the dock: a note to a running task, or the next request in this task ---

function dock() {
  const ta = h('textarea', { class: 'dock-input', rows: 2, id: 'composer-continue' });
  const title = h('p', { class: 'dock-title' });
  const sub = h('span', { class: 'dock-sub' });
  const meterFill = h('span', { class: 'ctx-meter-fill' });
  const meterText = h('span', { class: 'ctx-meter-text' });
  // An instrument, not a progress bar: a scale with quarter ticks, the 70 and 90 per cent marks
  // where it turns amber and red, and the reading in figures.
  const meter = h('button', { class: 'ctx-meter', type: 'button', hidden: true, title: 'How full the context is. Opens the context view', onclick: () => set({ tab: 'technical', techTab: 'context' }) },
    h('span', { class: 'ctx-meter-k', 'aria-hidden': 'true' }, 'CTX'),
    h('span', { class: 'ctx-meter-bar', 'aria-hidden': 'true' }, meterFill,
      [25, 50, 75].map((p) => h('i', { class: 'ctx-tick', style: `left:${p}%` })),
      h('i', { class: 'ctx-mark warn', style: 'left:70%' }), h('i', { class: 'ctx-mark bad', style: 'left:90%' })),
    meterText);
  const effort = createSelect('Effort for the next request', EFFORTS, '', { cls: 'effort-pick', prefix: 'Effort' });
  let effortSession = null, effortTouched = false;
  effort.addEventListener('change', () => { effortTouched = true; });
  const hint = h('span', { class: 'dock-hint' });
  const send = button('Continue', () => submit(), { kind: 'primary', icon: 'send', 'aria-keyshortcuts': 'Control+Enter' });
  const root = h('div', { class: 'dock', role: 'region', 'aria-label': 'Continue this task' },
    h('div', { class: 'dock-top' }, title, sub),
    h('div', { class: 'dock-field' }, ta),
    h('div', { class: 'dock-bar' }, effort, meter, h('span', { class: 'spacer' }), hint, send));
  const grow = () => { ta.style.height = 'auto'; ta.style.height = `${Math.min(ta.scrollHeight + 2, 220)}px`; };
  ta.addEventListener('input', grow);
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
        set({ tab: 'overview' });
        refreshSessions();
      }
      ta.value = ''; grow();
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

  function syncMeter() {
    const m = state.current ? meterInfo(state.current) : null;
    meter.hidden = !m;
    if (!m) return;
    const p = Math.min(100, Math.max(0, m.pct));
    meterFill.style.width = `${p.toFixed(1)}%`;
    meter.classList.toggle('warn', m.pct >= 70 && m.pct < 90);
    meter.classList.toggle('bad', m.pct >= 90);
    clear(meterText, h('b', { class: 'num' }, `${Math.round(m.pct)}%`), h('span', null, ` of ${kTokens(m.limit)}`));
    meter.setAttribute('aria-label', `Context ${Math.round(m.pct)} percent full, ${count(m.used)} of ${count(m.limit)} tokens. Open the context view`);
  }

  function update() {
    root.hidden = !state.current || state.view !== 'run';
    if (root.hidden) return;
    const l = live();
    const turns = runOf(state.current).events.filter((e) => e.type === 'end').length;
    root.classList.toggle('is-live', l);
    title.textContent = l ? 'Note to the agent' : 'Continue this task';
    sub.textContent = l ? 'It reads your note before its next step.' : `Turn ${turns + 1} · same folder, same history`;
    ta.placeholder = l ? 'Add a note: a correction, a detail, a preference' : 'Ask for the next thing in this task';
    ta.setAttribute('aria-label', l ? 'Note for the agent' : 'Next request in this task');
    ta.rows = l ? 2 : 3;
    send.lastChild.textContent = l ? 'Send note' : 'Continue';
    // While the run waits on the person, the answer above is the one primary action.
    send.classList.toggle('primary', !runOf(state.current).pending.length);
    hint.textContent = l ? 'Ctrl+Enter sends' : 'Ctrl+Enter continues';
    syncEffort(l);
    syncMeter();
  }

  return {
    root, update, input: ta,
    focus() { ta.focus(); },
    draft(text) { ta.value = text; grow(); ta.focus(); ta.setSelectionRange(text.length, text.length); },
  };
}

export const focusComposer = () => (state.current ? el.dock?.focus() : document.getElementById('composer')?.focus());
export { stopCurrent };
