// The task workspace (docs/designs/app-v3.md, "Panes, Markdown and quieter states"): the header
// (name, state, actions) over a pane layout. The conversation is the main pane and always shows:
// anything waiting on the person at its top, then the thread (your requests and notes, the agent's
// answers, what it is doing now), then the composer. Steps, Technical, Files, Progress and Details
// are panes beside or below it (ui/panes.js). No new task starts here.
import { h, clear, button, duration, money, count, isLive, toMs, liveSeconds, clockTime, clip, basename } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, run as runOf, currentSession, touch, modeLabel, memo, base, MODES } from '../store.js';
import { createSelect } from '../ui/select.js';
import { slashMenu, attachments } from '../ui/compose.js';
import { createPanes } from '../ui/panes.js';
import { md } from '../ui/markdown.js';
import { openShortcuts } from '../ui/shortcuts.js';
import { get, post, enc } from '../api.js';
import { summarize } from '../summary.js';
import { toast, loadRun, refreshSessions, openSettings, togglePinnedSession, openTask, openNewTask } from '../app.js';
import { confirmSheet, openPreview, sheet } from './sheets.js';
import {
  verdictOf, planOf, lastEnd, totals, act, stopCurrent, addCheckpoint, removeRun, exportRun, menuButton,
  approvalCard, questionCard, termBlock, updateBlocks, tickBlocks, refreshContext, meterInfo, kTokens, skeleton, errorBox, fail, timeOf,
} from './run.js';
import { stepRow } from './activity.js';
import { createTechnical, detailsParts } from './technical.js';
import { drawFiles, hasFiles } from './files.js';
import { renderHome } from './home.js';
import { artifactCard } from './artifacts.js';
import { createResearch, offerChip } from './research.js';

// The side panes, and the tab names the rest of the app uses for them (state.tab, Alt+digits).
const PANES = [
  { id: 'progress', title: 'Progress', icon: 'list', key: 'Alt+2' },
  { id: 'files', title: 'Files', icon: 'file', key: 'Alt+3' },
  { id: 'technical', title: 'Technical', icon: 'terminal', key: 'Alt+4' },
  { id: 'usage', title: 'Details', icon: 'gauge', key: 'Alt+5' },
  { id: 'context', title: 'Context', icon: 'layers', key: 'Alt+6' },
  { id: 'board', title: 'Board', icon: 'branch', key: 'Alt+7' },
  { id: 'processes', title: 'Processes', icon: 'cpu', key: 'Alt+8' },
  { id: 'research', title: 'Research', icon: 'research', key: 'Alt+9' },     // research-pane.md
];
// The steps live in the conversation now, so "activity" means the thread.
export const TAB_PANE = { technical: 'technical', files: 'files', progress: 'progress', usage: 'usage', context: 'context', board: 'board', processes: 'processes', details: 'usage', research: 'research' };
const DEFAULT_LAYOUT = {
  right: { size: 360, groups: [{ tabs: ['progress', 'files', 'usage', 'context', 'technical'], active: 'progress', grow: 1 }] },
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
let seenRes = 0;                   // events the research pane was told of
const cardFor = new Map();         // request id -> its card, kept across redraws so a locked card stays locked
const liveTerms = new Map();       // call id -> live block shown in the thread

export function mountTask(root) {
  el.root = root;
  el.home = h('div', { class: 'nt-scroll' });
  el.head = document.getElementById('strip-task');          // the task's small title, in the strip
  el.toggles = document.getElementById('strip-panes');      // the pane openers, in the strip
  el.attn = h('div', { class: 'ws-attn', 'aria-live': 'polite' });
  el.thread = h('div', { class: 'thread', role: 'log', 'aria-label': 'Conversation' });
  el.scroll = h('div', { class: 'conv-scroll', onscroll: onScroll }, el.thread);
  el.jump = h('button', { class: 'jump', type: 'button', hidden: true, onclick: () => { el.scroll.scrollTop = el.scroll.scrollHeight; } }, icon('arrowDown'), h('span', null, 'Jump to latest'));
  el.dock = dock();
  el.conv = h('section', { class: 'conv', 'aria-label': 'Conversation', tabindex: '-1' }, el.attn, el.scroll, el.jump, el.dock.root);
  el.panes = createPanes({
    main: el.conv, defaults: DEFAULT_LAYOUT,
    panes: PANES.map((p) => (p.id === 'files' ? { ...p, badge: () => { const n = shown && runOf(shown).changes?.length; return n ? String(n) : ''; } } : p)),
    render: renderPane, onLayout: renderToggles,
  });
  el.live = h('div', { class: 'sr-only', 'aria-live': 'polite', 'aria-atomic': 'true' });
  el.ws = h('section', { class: 'ws', 'aria-label': 'Task' }, el.panes.root);
  root.append(el.home, el.ws, el.live);

  let lastPlace = null;
  on(['current', 'view'], (st, keys) => { if (!keys.has('current') && base() === lastPlace) return; lastPlace = base(); render(); });
  on(['tab'], () => reveal(state.tab));
  on(['research'], () => views.research?.refresh());     // a crawl's progress, the person's research
  on(['techTab'], () => views.technical?.draw());
  on(['events'], onEvents);
  // A message being typed on a card is not wiped by the next live row.
  on(['tasks'], () => { renderHead(); if (!document.activeElement?.classList.contains('board-msg')) el.panes.refresh('board'); });
  on(['pending'], () => { renderAttention(); renderHead(); el.dock.update(); schedule(); });
  on(['delta'], () => { renderStream(); views.technical?.stream(); });
  on(['shell'], () => { updateBlocks(); schedule(); if (el.panes.shown().includes('technical')) views.technical?.sync(); });
  on(['sessions', 'runstatus'], () => { renderHead(); el.dock.update(); schedule(); });
  on(['view', 'current'], renderStripVisibility);
  on(['ctx'], () => { el.dock.update(); renderHead(); views.technical?.ctx(); el.panes.refresh('context'); });
  on(['changes'], () => { if (shown) { el.panes.refresh('files'); el.panes.rebuild(); } });
  on(['info'], () => { if (base() === 'run' && !state.current) drawHome(); });
  setInterval(tickBlocks, 1000);
  setInterval(() => { const s = currentSession(); if (s && shown && isLive(runOf(shown).status || s.status)) { pollHandover(); renderHead(); renderNowAge(); } }, 1000);
}

/** Show a pane by the app's tab name; "overview" is the conversation itself. */
function reveal(tab) {
  if (!shown) return;
  if (!tab || tab === 'overview' || tab === 'activity') { el.dock.focus(); return; }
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
    views.research?.destroy(); seenRes = 0;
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
  loadTasks(shown);
  const tl = tasksLine(runOf(shown).tasks);
  const mi = meterInfo(shown);
  const sig = JSON.stringify([shown, goal, status, v, tl, mi && Math.round(mi.pct), mi && kTokens(mi.used), handoverSig(), r.events.find((e) => e.type === 'start')?.admin === true, r.events.find((e) => e.type === 'start')?.sign_ins === true, r.events.find((e) => e.type === 'start')?.bot_checks === true, !!(s?.folder || s?.workdir), (state.pinnedSessions || []).includes(shown)]);
  if (sig === headSig && el.head.firstChild) { const t = el.head.querySelector('.menu-trigger'); if (t) t.title = [goal, v?.[1], facts.join(' · '), hoverFacts(r, s)].filter(Boolean).join('\n'); return; }
  headSig = sig;
  const actions = [];
  if (status === 'running' || status === 'waiting') {
    actions.push(iconBtn('pause', 'Pause before the next step', () => act(shown, 'pause')));
    actions.push(iconBtn('stop', 'Stop the run (Ctrl+.)', () => stopCurrent(), 'stop'));
  }
  if (status === 'paused') {
    actions.push(iconBtn('play', 'Resume', () => act(shown, 'unpause'), 'go'));
    actions.push(iconBtn('stop', 'Stop the run (Ctrl+.)', () => stopCurrent(), 'stop'));
  }
  if (status === 'stopped') actions.push(iconBtn('play', 'Resume from where it stopped', () => act(shown, 'resume'), 'go'));
  const id = shown;
  const folder = s?.folder || s?.workdir;
  const pinned = (state.pinnedSessions || []).includes(id);
  const kind = v?.[0] || 'none';
  const title = [goal, v?.[1], facts.join(' · '), hoverFacts(r, s)].filter(Boolean).join('\n');
  // The title is the menu's trigger: a small name, the chevron, the task's own actions.
  const menu = menuButton(goal, [
    [pinned ? 'Unpin from the list' : 'Pin to the top of the list', () => togglePinnedSession(id)],
    status ? ['Mark a checkpoint', () => addCheckpoint(id)] : null,
    folder ? ['Show the folder', () => post('/api/reveal', { path: folder }).catch(fail)] : null,
    status && !isLive(status) ? ['Export as Markdown', () => exportRun(id, 'md')] : null,
    status && !isLive(status) ? ['Export the event log (JSON)', () => exportRun(id, 'json')] : null,
    '-',
    ['Reset the pane layout', () => el.panes.reset()],
  ], { icon: null, kind: 'strip-title', title, align: 'start' });
  menu.querySelector('.menu-trigger').append(icon('chevronDown', 'strip-chev'));
  // A task that worked shows no mark; waiting, working, may-be-wrong and a bad end do.
  clear(el.head,
    kind !== 'done' && kind !== 'none' ? h('span', { class: `strip-mark k-${kind}`, role: 'img', 'aria-label': v?.[1] || '', title: v?.[1] || '' }, glyph(kind)) : null,
    ['need', 'unsure', 'doubt'].includes(kind) ? h('span', { class: `strip-word k-${kind}` }, v[1]) : null,
    menu,
    tl ? h('button', { class: 'strip-tasks', type: 'button', title: 'Open the task board', onclick: () => el.panes.reveal('board') }, tl) : null,
    r.events.find((e) => e.type === 'start')?.sign_ins === true ? h('span', { class: 'strip-badge', title: 'This task may type your saved sign-ins and codes' }, 'Sign-ins on') : null,
    r.events.find((e) => e.type === 'start')?.admin === true ? h('span', { class: 'strip-badge', title: 'This task may run administrator commands after your Yes in the Windows prompt' }, 'Administrator on') : null,
    r.events.find((e) => e.type === 'start')?.bot_checks === true ? h('span', { class: 'strip-badge', title: 'This task may solve CAPTCHAs and bot checks itself' }, 'Bot checks on') : null,
    el.facts = h('span', { class: 'strip-facts num', hidden: true }),
    handoverPill(status),
    mi ? meter(mi, true) : null,
    actions.length ? h('span', { class: 'strip-acts', role: 'group', 'aria-label': 'Run' }, actions) : null);
  document.title = `${goal.slice(0, 60)} · cuse`;
}

const iconBtn = (ic, label, fn, cls = '') => h('button', { class: `strip-btn ${cls}`.trim(), type: 'button', 'aria-label': label.replace(/ \(.*\)$/, ''), title: label, onclick: fn }, icon(ic));

// The pane openers: one small icon each; pressed while the pane shows.
function renderToggles() {
  if (!el.toggles) return;
  const shownNow = el.panes ? el.panes.shown() : [];
  clear(el.toggles, PANES.map((p) => {
    const on = shownNow.includes(p.id);
    return h('button', {
      class: `strip-btn${on ? ' on' : ''}`, type: 'button', 'aria-pressed': String(on), 'aria-label': p.title, title: `${p.title} (${p.key})`,
      onclick: () => (on ? el.panes.close(p.id) : el.panes.reveal(p.id, { focus: false })),
    }, icon(p.icon));
  }));
}

function renderStripVisibility() {
  const onTask = base() === 'run' && !!state.current;
  el.head.hidden = !onTask; el.toggles.hidden = !onTask;
  if (onTask) renderToggles();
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
  const start = r.events.find((e) => e.type === 'start');
  const trusts = (start?.untrusted || []).filter((u) => !TRUST_DONE.has(`${shown}|${u.kind}|${u.digest}`)).map((u) => trustCard(shown, start, u));
  clear(el.attn, trusts, cards);
  el.attn.hidden = !cards.length && !trusts.length;
  if (cards.length > had) {
    el.attn.scrollTop = 0;
    el.live.textContent = r.pending[0].kind === 'question' ? 'The agent asked you a question.' : 'The agent is waiting for your permission.';
  }
}

// The project file's hooks or MCP servers that are off until the person trusts them
// (platform.md W16). Granted only by this click; it applies from the next run in that folder.
const TRUST_DONE = new Set();
function trustCard(sid, start, u) {
  const key = `${sid}|${u.kind}|${u.digest}`;
  const what = u.kind === 'project-hooks' ? 'hooks' : 'MCP servers';
  const locked = u.status === 'locked';
  const close = () => { TRUST_DONE.add(key); renderAttention(); };
  const cmds = u.commands?.length ? h('pre', { class: 'mono code' }, u.commands.join('\n')) : null;
  const diff = u.status === 'changed' && u.before ? h('div', { class: 'trust-diff' },
    h('div', null, h('p', { class: 'small muted' }, 'Trusted before'), h('pre', { class: 'mono code' }, u.before)),
    h('div', null, h('p', { class: 'small muted' }, 'Now'), h('pre', { class: 'mono code' }, u.content))) : h('details', null, h('summary', { class: 'small' }, 'The content'), h('pre', { class: 'mono code' }, u.content));
  return h('section', { class: 'card ask trust', role: 'group', 'aria-label': 'Project content to trust' },
    h('div', { class: 'card-head' }, icon('shield'), h('h2', null, `This project's ${what} are off`)),
    h('p', { class: 'what' }, start.untrusted_line || ''),
    h('p', { class: 'why small muted mono' }, u.folder),
    cmds ? h('p', { class: 'small' }, 'They would run:') : null, cmds, diff,
    h('div', { class: 'card-actions' }, locked ? h('span', { class: 'small muted' }, 'Set by your organization') : button('Trust these', async (ev) => {
      ev.currentTarget.disabled = true;
      try { await post('/api/trust', { folder: u.folder, kind: u.kind, digest: u.digest }); toast(`Trusted. The ${what} run from the next task in this folder.`); close(); }
      catch (e) { toast(e.message, 'error'); ev.currentTarget.disabled = false; }
    }), h('span', { class: 'spacer' }), button('Keep them off', close, { kind: 'quiet' })));
}

// --- presence (core-next.md C1): who has the PC while a run goes ---

let handover = null;          // GET /api/handover, polled each second while a run is live
let handoverBusy = false;
async function pollHandover() {
  if (handoverBusy) return;
  handoverBusy = true;
  try { handover = await get('/api/handover'); } catch { handover = null; }
  handoverBusy = false;
  renderHead();
}
const handoverSig = () => (handover ? [handover.on, handover.paused, handover.registered, handover.label] : null);
function handoverPill(status) {
  const hv = handover;
  if (!hv?.on || !isLive(status)) return null;
  const act = (action) => post('/api/handover', { action }).then(pollHandover, (e) => toast(e.message, 'error'));
  const full = hv.label || (hv.paused ? 'Paused for you' : 'cuse is working');
  return h('span', { class: `handover-pill${hv.paused ? ' paused' : ''}`, role: 'status', title: full },
    h('span', { class: 'handover-full' }, full), h('span', { class: 'handover-short' }, hv.paused ? 'Paused for you' : 'Working'),
    hv.registered === false ? h('span', { class: 'handover-warn', title: 'Another program owns this key: use the button instead' }, icon('alert')) : null,
    hv.paused ? h('button', { class: 'handover-btn', type: 'button', onclick: () => act('resume') }, 'Resume')
      : h('button', { class: 'handover-btn', type: 'button', onclick: () => act('pause') }, 'Take over'));
}

// --- processes the agent started (GET /api/processes, held-processes.md) ---
// Every task's, newest first: running ones with Stop (by pid, only ones cuse started); ended
// ones folded below. The pane refreshes every 2 s while it shows.
let procTimer = null;
async function drawProcesses(body) {
  let rows;
  try { rows = await get('/api/processes'); }
  catch (e) {
    clear(body, h('p', { class: 'empty small muted' }, e.status === 404 ? 'The list of processes needs a newer cuse server.' : `The processes could not be loaded. ${e.message}`));
    return;
  }
  const goalOf = (sid) => state.sessions.find((s) => s.id === sid)?.goal || sid;
  const running = rows.filter((p) => p.state === 'running');
  const ended = rows.filter((p) => p.state !== 'running').slice(0, 20);
  const row = (p) => h('li', { class: `proc-row st-${p.state}` },
    h('div', { class: 'proc-main' },
      h('code', { class: 'mono proc-cmd', title: p.command }, p.command || `pid ${p.pid}`),
      h('span', { class: 'small muted proc-sub' }, `pid ${p.pid} · ${p.started ? clockTime(p.started * 1000) : ''} · ${clip(goalOf(p.session), 60)}`)),
    p.state === 'running'
      ? button('Stop', async (ev) => {
        ev.currentTarget.disabled = true;
        try { const res = await post(`/api/processes/${enc(p.pid)}/stop`); toast(res.message || (res.stopped ? 'Stopped.' : 'Not stopped.'), res.stopped ? '' : 'error'); }
        catch (e) { toast(e.message, 'error'); }
        drawProcesses(body);
      }, { kind: 'quiet small' })
      : h('span', { class: 'small muted' }, p.state));
  clear(body, h('div', { class: 'procs' },
    running.length ? h('ul', { class: 'proc-list' }, running.map(row)) : h('p', { class: 'empty small muted' }, 'No process the agent started is running.'),
    ended.length ? h('details', { class: 'proc-ended' }, h('summary', { class: 'small muted' }, `Ended (${ended.length})`), h('ul', { class: 'proc-list' }, ended.map(row))) : null));
  clearTimeout(procTimer);
  procTimer = setTimeout(() => { if (el.panes.shown().includes('processes') && body.isConnected) drawProcesses(body); }, 2000);
}

// --- background tasks (W21): the board and the strip's count ---

const TASK_STATES = ['queued', 'running', 'waiting', 'blocked', 'done', 'failed', 'cancelled'];
const tasksLoading = new Set();
async function loadTasks(id) {
  const r = runOf(id);
  if (r.tasks !== null || tasksLoading.has(id)) return;
  tasksLoading.add(id);
  try { r.tasks = await get(`/api/sessions/${enc(id)}/tasks`); } catch { r.tasks = []; }
  tasksLoading.delete(id);
  if (id === shown) { renderHead(); el.panes.refresh('board'); }
}

/** "3 tasks: 1 running, 2 done", or "" when the session has none. */
function tasksLine(list) {
  if (!list?.length) return '';
  const n = {};
  for (const t of list) n[t.state] = (n[t.state] || 0) + 1;
  const parts = TASK_STATES.filter((k) => n[k]).map((k) => `${n[k]} ${k === 'waiting' ? 'waiting for you' : k}`);
  return `${list.length} task${list.length === 1 ? '' : 's'}: ${parts.join(', ')}`;
}

function boardPane(id) {
  const list = runOf(id).tasks;
  if (list === null) return skeleton(3);
  if (!list.length) return h('p', { class: 'empty small muted' }, 'No background tasks in this run.');
  const cols = TASK_STATES.filter((k) => list.some((t) => t.state === k) || ['queued', 'running', 'done'].includes(k));
  return h('div', { class: 'board' }, cols.map((k) => {
    const mine = list.filter((t) => t.state === k);
    return h('section', { class: `board-col st-${k}`, 'aria-label': k },
      h('h3', { class: 'board-head' }, k === 'waiting' ? 'waiting for you' : k, h('span', { class: 'num muted' }, String(mine.length))),
      mine.map((t) => taskCard(id, t)));
  }));
}

function taskCard(sid, t) {
  const live = ['running', 'waiting', 'blocked'].includes(t.state);
  const result = String(t.result || '').trim().split('\n').filter(Boolean).pop() || '';
  const claims = Array.isArray(t.claims) ? t.claims : t.claims ? [String(t.claims)] : [];
  // Message: a small field opens in the card; Enter sends, Escape closes. The words reach the
  // task as the person's own note.
  const field = h('input', { class: 'input board-msg', type: 'text', placeholder: 'Message to this task', 'aria-label': `Message to ${t.title || 'the task'}`, hidden: true });
  field.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') { field.hidden = true; return; }
    if (ev.key !== 'Enter' || !field.value.trim()) return;
    const text = field.value.trim();
    post(`/api/sessions/${enc(sid)}/tasks/${enc(t.id)}/message`, { text }).then(() => { field.value = ''; field.hidden = true; toast('Message sent to the task'); }, (e) => toast(e.message, 'error'));
  });
  const msg = () => { field.hidden = !field.hidden; if (!field.hidden) field.focus(); };
  const cancel = () => post(`/api/sessions/${enc(sid)}/tasks/${enc(t.id)}/cancel`).then(() => toast('Cancelling the task'), (e) => toast(e.message, 'error'));
  return h('article', { class: 'board-card' },
    h('div', { class: 'board-card-top' }, h('span', { class: 'board-agent small muted' }, t.agent || 'agent'), t.steps != null ? h('span', { class: 'num small muted' }, `${t.steps} steps`) : null),
    h('p', { class: 'board-title' }, t.title || `Task ${t.id}`),
    claims.length ? h('p', { class: 'board-claims small mono muted', title: claims.join('\n') }, claims.join(', ')) : null,
    result ? h('p', { class: 'board-result small' }, result) : null,
    live ? h('div', { class: 'board-acts' }, button('Message', msg, { kind: 'quiet small' }), button('Cancel', cancel, { kind: 'quiet small' })) : null,
    live ? field : null);
}

// --- panes ---

function renderPane(id, body) {
  if (!shown) { clear(body); return; }
  const r = runOf(shown);
  if (r.load !== 'ready') { clear(body, skeleton(4)); return; }
  const s = currentSession();
  if (id === 'progress') clear(body, progressSection(r, s));
  else if (id === 'usage') clear(body, detailsParts(shown).usage);
  else if (id === 'context') clear(body, contextPane());
  else if (id === 'board') clear(body, boardPane(shown));
  else if (id === 'processes') drawProcesses(body);
  else if (id === 'files') drawFiles(shown, body);
  else if (id === 'research') {
    if (!views.research) views.research = createResearch(shown);
    if (body.firstChild !== views.research.root) clear(body, views.research.root);
    views.research.draw();
  }
  else if (id === 'technical') {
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
  if (el.panes.shown().includes('technical')) views.technical?.sync();
  if (views.research) for (; seenRes < r.events.length; seenRes++) views.research.event(r.events[seenRes]);
  else seenRes = r.events.length;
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
    el.panes.refresh('progress'); el.panes.refresh('usage');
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
  // Steps sit between the messages like a log: consecutive ones fold into one "N steps" group.
  let group = [];
  const flush = (last) => {
    if (!group.length) return;
    items.push(stepsGroup(group, last && live));
    group = [];
  };
  const isStep = (e) => !['start', 'end', 'artifact'].includes(e.type) && !(e.type === 'user' && (e.follow_up || e.from_person)) && (e.type !== 'tool' || e.name !== 'finish');
  for (const e of r.events) {
    if (isStep(e)) { if (e.type !== 'user') group.push(e); continue; }
    flush(false);
    if (e.type === 'start') items.push(you(e.goal || s?.goal || '', null, e));
    else if (e.type === 'user' && e.follow_up) items.push(you(e.request || e.content || '', null, e));
    else if (e.type === 'user' && e.from_person) items.push(you(String(e.content || '').replace(PERSON_NOTE, ''), 'note', e));
    else if (e.type === 'artifact') items.push(artifactCard(shown, e));
    else if (e.type === 'end') items.push(e === lastEndEv && !live ? outcome(r, s, v, e, onPath) : answerOf(e, onPath));
  }
  flush(true);
  if (live) items.push(nowSection(r, s, v));
  for (const c of localCards.get(shown) || []) items.push(c);
  clear(el.thread, items);
  renderStream();
  if (follow) el.scroll.scrollTop = el.scroll.scrollHeight;
}

const openGroups = new Map();     // task -> first seq of each group the person opened (or closed)

/** A run of steps: one line when folded ("12 steps", the latest one), its rows when open. */
function stepsGroup(events, current) {
  const key = events[0].seq;
  const mine = openGroups.get(shown) || new Map();
  openGroups.set(shown, mine);
  const tools = events.filter((e) => e.type === 'tool');
  const failed = tools.filter((e) => e.ok === false).length;
  const lastTool = [...tools].reverse().find((e) => e.name !== 'update_plan');
  const lastText = lastTool ? summarize(lastTool.name, lastTool.args, lastTool.content, lastTool.data).text : '';
  const open = mine.has(key) ? mine.get(key) : current;
  const list = h('ol', { class: 'act-list steps-rows' });
  const fill = () => {
    if (list.childElementCount) return;
    const frag = document.createDocumentFragment();
    for (const e of events) { const row = stepRow(e, shown, inspect); if (row) frag.append(row); }
    list.append(frag);
  };
  const d = h('details', { class: `steps${failed ? ' has-bad' : ''}`, open },
    h('summary', { class: 'steps-head' },
      icon('chevronRight', 'steps-chev'),
      h('span', { class: 'steps-n' }, `${tools.length || events.length} step${(tools.length || events.length) === 1 ? '' : 's'}`),
      failed ? h('span', { class: 'steps-bad' }, icon('alert'), `${failed} failed`) : null,
      lastText ? h('span', { class: 'steps-last ell' }, lastText) : null,
      h('span', { class: 'msg-time num' }, timeOf(events[events.length - 1]))),
    list);
  if (open) fill();
  d.addEventListener('toggle', () => { mine.set(key, d.open); if (d.open) fill(); });
  return d;
}

function you(text, kind, e) {
  const box = h('article', { class: `msg you${kind ? ` ${kind}` : ''}` },
    h('div', { class: 'msg-who' }, kind === 'note' ? 'Your note' : 'You', h('span', { class: 'msg-time num' }, timeOf(e))),
    h('div', { class: 'msg-text md' }, md(text)));
  // The time and actions sit on their own line under the bubble, right-aligned.
  return h('div', { class: 'you-wrap' }, box, promptActions(text, kind === 'note' ? null : e));
}

// Per-prompt actions (docs/designs/app.md, "Per-prompt actions"): under each of the person's
// prompts, how long ago, then Branch, Retry, Edit and Copy, shown on hover. A note gets Copy only.
function ago(t) {
  const s = Math.max(0, (Date.now() - toMs(t)) / 1000);
  const n = (v, w) => `${v} ${w}${v === 1 ? '' : 's'} ago`;
  if (s < 45) return 'just now';
  if (s < 3600) return n(Math.max(1, Math.round(s / 60)), 'minute');
  if (s < 86400) return n(Math.round(s / 3600), 'hour');
  return n(Math.round(s / 86400), 'day');
}
function promptActions(text, e) {
  const sid = state.current;
  const act = (ic, label, fn) => h('button', { class: 'pa-btn', type: 'button', 'aria-label': label, 'data-tip': label, title: label, onclick: fn }, icon(ic));
  const go = async (action, newText) => {
    try {
      const out = await post(`/api/sessions/${enc(sid)}/from-prompt`, { seq: e.seq, action, text: newText });
      await refreshSessions();
      if (!out.id) { openNewTask(out.text); return; }
      await loadRun(out.id).catch(() => {});
      openTask(out.id);
      if (action === 'branch') requestAnimationFrame(() => el.dock?.draft(out.text));
    } catch (err) { toast(err.message, 'error'); }
  };
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); toast('Prompt copied.'); } catch { toast('Copy did not work here.', 'error'); }
  };
  const t = e?.t;
  return h('div', { class: 'prompt-actions' },
    t ? h('span', { class: 'pa-time', title: timeOf(e) }, ago(t)) : null,
    e ? act('branch', 'Branch: a new conversation from here', () => go('branch')) : null,
    e ? act('retry', 'Retry: run this prompt again from here', () => go('retry')) : null,
    e ? act('pencil', 'Edit: change the prompt and run it from here', () => editPrompt(text, (v) => go('edit', v))) : null,
    act('copy', 'Copy the prompt', copy));
}
function editPrompt(text, done) {
  const ta = h('textarea', { class: 'input', rows: '5', 'aria-label': 'The prompt' });
  ta.value = text;
  const run = button('Run', () => { const v = ta.value.trim(); if (!v) return ta.focus(); s.close(); done(v); }, { kind: 'primary' });
  const s = sheet({
    title: 'Edit and run from here',
    body: h('div', { class: 'sheet-body' },
      h('p', { class: 'muted small' }, 'A new branch is made from just before this prompt and runs the edited one. This conversation is kept; files it changed are not put back.'),
      ta, h('div', { class: 'sheet-foot' }, h('span', { class: 'spacer' }), button('Cancel', () => s.close(), { kind: 'quiet' }), run)),
  });
  ta.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); run.click(); } });
  setTimeout(() => { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }, 50);
}

/** An earlier turn's answer. A doubted or unconfirmed one keeps its amber mark. */
function answerOf(e, onPath) {
  const unsure = e.status === 'doubted' || (e.status === 'done' && e.verified !== 'yes');
  const bad = e.status !== 'done' && e.status !== 'doubted' && e.status !== 'plan';
  return h('article', { class: `msg agent${unsure ? ' unconfirmed' : ''}${bad ? ' bad' : ''}` },
    h('div', { class: 'msg-who' }, 'cuse', unsure ? h('span', { class: 'msg-flag' }, icon('alert'), 'May be wrong') : null, h('span', { class: 'msg-time num' }, timeOf(e))),
    e.answer ? h('div', { class: 'msg-text md' }, md(e.answer, { onPath })) : e.error ? h('p', { class: 'msg-text' }, clip(e.error.split('\n')[0], 300)) : h('p', { class: 'muted' }, 'No answer.'));
}

function outcome(r, s, v, end, onPath) {
  const kind = v?.[0] || 'stop';
  const status = r.status || s?.status;
  const reason = kind === 'doubt' ? v[2] : '';
  const next = [];
  // Plan mode (claude-code-adoption.md, 5): the answer is the plan. Approve is a follow-up on the same
  // session (every tool, plan mode off); Change is the box below.
  const planned = status === 'plan' || end?.status === 'plan';
  if (planned) next.push(button('Approve', async () => {
    try { await post(`/api/sessions/${enc(state.current)}/follow_up`, { text: 'Approved: carry out the plan.' }); refreshSessions(); atBottom = true; } catch (e) { fail(e); }
  }, { icon: 'check', kind: 'primary' }));
  else if (kind === 'unsure') next.push(button('Ask it to verify', () => el.dock.draft('Check your answer against the goal, step by step, and show the evidence for each part.'), { icon: 'check', kind: 'primary' }));
  else if (kind === 'doubt') next.push(button('Ask it to fix this', () => el.dock.draft(`An independent check did not confirm the result:\n${reason}\nFix this, then verify the result again.`), { icon: 'send', kind: 'primary' }));
  else if (status === 'stopped') next.push(button('Resume', () => act(shown, 'resume'), { icon: 'play', kind: 'primary' }));
  else if (status === 'out_of_budget') next.push(button('Continue with more', () => el.dock.draft('Carry on from where you stopped and finish the goal.'), { icon: 'send', kind: 'primary' }),
    button('Change the limits', () => openSettings('limits'), { icon: 'settings', kind: 'quiet' }));
  else if (kind === 'stop') next.push(button('See the technical log', () => { el.panes.reveal('technical'); }, { icon: 'terminal', kind: 'quiet' }));
  const unsure = kind === 'unsure' || kind === 'doubt';
  return h('article', { class: `msg agent outcome k-${kind}${unsure ? ' unconfirmed' : ''}` },
    h('div', { class: 'msg-who' }, 'cuse', h('span', { class: 'msg-time num' }, timeOf(end))),
    // May be wrong: the large mark and the reasons stay; this is what tells the person to look.
    unsure ? h('div', { class: 'verdict' }, h('span', { class: 'verdict-glyph', 'aria-hidden': 'true' }, glyph(kind)), h('p', { class: 'verdict-word' }, v[1])) : null,
    unsure ? h('p', { class: 'verdict-why' }, kind === 'doubt' ? 'Not confirmed by the check:' : v[2]) : null,
    kind === 'doubt' ? h('ul', { class: 'verdict-reasons' }, reason.split('\n').map((x) => x.trim()).filter(Boolean).map((x) => h('li', null, x))) : null,
    // Ended badly: one line saying why, in red.
    kind === 'stop' && !planned ? h('p', { class: 'ended-why' }, icon('x'), h('span', null, v[2] || v[1])) : null,
    planned ? h('p', { class: 'muted' }, 'This is a plan. Nothing has been changed. Approve it, or write what to change below.') : null,
    end?.answer ? h('div', { class: 'msg-text md' }, md(end.answer, { onPath })) : null,
    end?.error && kind === 'stop' && end.error.trim().includes('\n') ? h('pre', { class: 'answer-error mono' }, end.error) : null,
    !end?.answer && !end?.error && kind !== 'stop' ? h('p', { class: 'muted' }, 'The run ended without an answer.') : null,
    summaryFoot(r, end, onPath),
    next.length ? h('div', { class: 'next-row' }, next) : null);
}

// Under the final answer, like a change summary: the files this turn changed and the commands
// it ran, each opening to the list (a file opens its preview).
const CHANGES = /write|edit|create|move|copy|rename|delete|remove|append/;
function summaryFoot(r, end, onPath) {
  const endAt = r.events.indexOf(end);
  let from = endAt;
  while (from > 0 && !['start', 'user'].includes(r.events[from - 1].type)) from--;
  const turn = r.events.slice(Math.max(0, from), endAt < 0 ? undefined : endAt);
  const files = [...new Set(turn.filter((e) => e.type === 'tool' && e.ok !== false && CHANGES.test(e.name || '') && (e.args?.path || e.args?.dest))
    .map((e) => String(e.args.dest || e.args.path)))];
  const cmds = turn.filter((e) => e.type === 'tool' && typeof e.args?.command === 'string' && e.args.command.trim()).map((e) => ({ cmd: e.args.command, ok: e.ok !== false }));
  if (!files.length && !cmds.length) return null;
  const root = String(currentSession()?.workdir || '').replace(/[\\/]+$/, '');
  const rel = (p) => (root && p.toLowerCase().startsWith(root.toLowerCase() + '\\') ? p.slice(root.length + 1) : p);
  const part = (label, n, body) => h('details', { class: 'sum-part' }, h('summary', null, icon('chevronRight'), h('span', null, label), h('span', { class: 'num muted' }, String(n))), body);
  return h('div', { class: 'sum-foot' },
    files.length ? part('Changed files', files.length, h('ul', { class: 'sum-list' }, files.map((p) => {
      const open = onPath?.(p);
      return h('li', { title: p }, open ? h('button', { class: 'link mono', type: 'button', onclick: open }, rel(p)) : h('span', { class: 'mono' }, rel(p)));
    }))) : null,
    cmds.length ? part('Commands', cmds.length, h('ul', { class: 'sum-list' }, cmds.map((c) => h('li', { class: c.ok ? '' : 'bad' }, h('code', { class: 'mono' }, c.cmd))))) : null);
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

// Model, mode, cost and folder: one line in the title's hover card (they were the thin Details pane).
function hoverFacts(r, s) {
  const t = totals(r);
  const cost = t.turns ? t.cost : s?.cost;
  const folder = s?.workdir || s?.folder;
  return [modelOf(r, s), modeLabel(s?.mode || state.info?.config?.mode), cost != null ? money(cost) : '', folder ? `in ${basename(folder)}` : ''].filter(Boolean).join(' · ');
}
const modelOf = (r, s) => s?.model || [...r.events].reverse().find((e) => e.type === 'assistant' && e.model)?.model || '';
const shortModel = (m) => String(m || '').split(/[:/]/).pop();

// The Context pane: the instrument on top, then Drop and Compact.
function contextPane() {
  const m = meterInfo(shown);
  // The pane's own Context section holds the figure; the header's ring is the at-a-glance one.
  void m;
  return h('div', { class: 'ctx-pane' }, detailsParts(shown).ctx);
}

// The context meter: a slim bar, used / limit and the percentage; calm under 60 %, amber to
// 85 %, red above. The tooltip breaks the context down (GET /api/sessions/{sid}/context).
// The loop shortens old long results past half the limit and compacts when it is full.
const KIND_WORDS = { system: 'System prompt', tools: 'Tools', person: 'Your messages', reminders: 'Reminders', assistant: 'Agent replies', tool_results: 'Tool results', summaries: 'Summaries' };
function ctxBreakdown(id) {
  const c = runOf(id).ctxData || {};
  const parts = c.by_kind || {};
  const lines = Object.entries(parts).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${KIND_WORDS[k] || k}: ${kTokens(v)}`);
  return [...lines, 'Old long results are shortened past 50 %; compacts at 100 %.'].join('\n');
}
function meter(m, compact = false) {
  const p = Math.min(100, Math.max(0, m.pct));
  const step = m.pct > 85 ? ' bad' : m.pct >= 60 ? ' warn' : '';
  // A small ring and the percentage; the tokens and the breakdown are in the hover card.
  const C = 2 * Math.PI * 6.5;
  // Built node by node: no HTML strings in this code (test_live_shell_ui).
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  for (const [k, v] of [['viewBox', '0 0 16 16'], ['width', '16'], ['height', '16'], ['aria-hidden', 'true']]) svg.setAttribute(k, v);
  for (const [cls, dash] of [['ring-bg', null], ['ring-fg', `${(C * p / 100).toFixed(2)} ${C.toFixed(2)}`]]) {
    const c = document.createElementNS(NS, 'circle');
    for (const [k, v] of [['cx', '8'], ['cy', '8'], ['r', '6.5'], ['class', cls]]) c.setAttribute(k, v);
    if (dash) { c.setAttribute('stroke-dasharray', dash); c.setAttribute('transform', 'rotate(-90 8 8)'); }
    svg.append(c);
  }
  const btn = h('button', {
    class: `ctx-meter ring${step}${compact ? ' slim' : ''}`, type: 'button', title: `Context\n${count(m.used)} of ${count(m.limit)} tokens (${Math.round(m.pct)} %)\n\n${ctxBreakdown(shown)}`,
    'aria-label': `Context ${Math.round(m.pct)} percent full, ${count(m.used)} of ${count(m.limit)} tokens. Open the context view`,
    onclick: () => el.panes.reveal('context'),
  }, h('span', { class: 'ctx-ring' }), h('span', { class: 'ctx-meter-text num' }, `${Math.round(m.pct)}%`),
  compact ? null : h('span', { class: 'ctx-meter-sub num' }, `${kTokens(m.used)} of ${kTokens(m.limit)} tokens`));
  btn.querySelector('.ctx-ring').append(svg);
  return btn;
}

// --- the composer: a note to a running task, or the next request in this task ---

// --- commands in the chat: typed into the composer, answered here, never sent to the agent ---

const COMMANDS = [
  ['/usage', 'Tokens, cache, cost and budget for this task'],
  ['/context', 'How full the context is; drop or compact'],
  ['/help', 'The commands you can type here'],
];
const localCards = new Map();      // task -> cards shown at the end of its thread (this view only)

function localCard(cmd) {
  const sid = shown;
  const list = localCards.get(sid) || [];
  let body;
  if (cmd === '/usage') body = detailsParts(sid).usage;
  else if (cmd === '/context') body = contextPane();
  else body = h('dl', { class: 'cmd-help' }, COMMANDS.map(([c, what]) => h('div', null, h('dt', { class: 'mono' }, c), h('dd', null, what))),
    h('p', { class: 'small muted' }, 'These run here and are not sent to the agent. Anything else you type is sent as usual.'));
  const card = h('article', { class: 'msg cmd-card', 'aria-label': `${cmd}, shown here only` },
    h('div', { class: 'msg-who' }, h('span', { class: 'mono' }, cmd), h('span', { class: 'cmd-local' }, 'only you see this'),
      h('button', { class: 'cmd-x', type: 'button', 'aria-label': `Close ${cmd}`, title: 'Close', onclick: () => { localCards.set(sid, (localCards.get(sid) || []).filter((x) => x !== card)); card.remove(); } }, icon('x'))),
    body);
  list.push(card);
  localCards.set(sid, list.slice(-6));
  atBottom = true;
  renderThread();
}

// --- the composer: a note to a running task, or the next request in this task ---

function dock() {
  const ta = h('textarea', { class: 'dock-input', rows: 2, id: 'composer-continue' });
  // The model and the effort, as one quiet control: "deepseek-flash · Medium" opens the effort list.
  const effort = createSelect('Model and effort for the next request', EFFORTS, '', { cls: 'effort-pick quiet-pick', prefix: ' ' });
  let effortSession = null, effortTouched = false;
  const drafts = new Map();
  effort.addEventListener('change', () => { effortTouched = true; });
  // This task's permission mode: a choice here applies to this task from its next request on
  // (follow_up's `mode`, checked by the server as for a new run). Settings keeps the default.
  const mode = createSelect('This task’s permissions', MODES, '', { cls: 'dock-mode quiet-pick' });
  let modeSession = null, modeTouched = false;
  mode.addEventListener('change', () => { modeTouched = true; });
  // Send: a filled return glyph, live when there is text.
  const send = h('button', { class: 'dock-send', type: 'button', 'aria-keyshortcuts': 'Control+Enter', onclick: () => submit() },
    sendGlyph(), h('span', { class: 'sr-only' }, 'Continue'));
  // A "/" at the start lists the app's commands and the person's own (compose.js); files and
  // images are attached with the paperclip, by dropping or by pasting.
  const menu = slashMenu(ta, { local: COMMANDS, onLocal: () => submit() });
  const offer = offerChip();          // research-pane.md 6: "Continue from" what the person did in the pane
  const att = attachments({ workdir: () => currentSession()?.workdir || currentSession()?.folder || '', onError: (t) => toast(t, 'error') });
  const root = h('div', { class: 'dock', role: 'region', 'aria-label': 'Write to this task' },
    menu.root,
    att.chips,
    h('div', { class: 'dock-box' }, att.button, att.input, h('div', { class: 'dock-field' }, ta), send),
    h('div', { class: 'dock-under' }, mode, offer.el, h('span', { class: 'spacer' }), effort));
  att.wire(root);
  const grow = () => { ta.style.height = 'auto'; ta.style.height = `${Math.min(ta.scrollHeight + 2, 220)}px`; };
  const sync = () => { send.classList.toggle('live', !!ta.value.trim()); send.disabled = !ta.value.trim(); };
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
    // A local command is answered in the view; it never reaches the agent or an approval.
    const cmd = text.toLowerCase();
    if (COMMANDS.some(([c]) => c === cmd)) { ta.value = ''; grow(); sync(); localCard(cmd); return; }
    if (att.busy()) { toast('Wait a moment: an attachment is still being saved.'); return; }
    const full = text + att.suffix();
    busy = true; send.disabled = true;
    const level = effort.value && !effort.disabled ? { effort: effort.value } : {};
    if (modeTouched && mode.value) level.mode = mode.value;
    try {
      if (live()) {
        await post(`/api/sessions/${enc(state.current)}/message`, { text: full });
        toast('Note sent. The agent reads it before its next step.');
      } else {
        await post(`/api/sessions/${enc(state.current)}/follow_up`, { text: full, ...level, ...(offer.wanted() ? { pane: true } : {}) });
        refreshSessions();
      }
      ta.value = ''; grow(); att.clear();
      atBottom = true;
    } catch (e) { fail(e); }
    finally { busy = false; sync(); }
  }

  // The picker starts from the effort the session reports; a choice of the person's stays until they send.
  function syncEffort(l) {
    const c = state.current ? runOf(state.current).ctxData : null;
    if (state.current !== effortSession) {
      // Each task keeps its own unsent words; switching tasks never carries a draft across.
      if (effortSession) drafts.set(effortSession, ta.value);
      effortSession = state.current; effortTouched = false; effort.value = '';
      ta.value = drafts.get(state.current) || ''; grow();
    }
    if (!effortTouched) effort.value = EFFORTS.some(([v]) => v === c?.effort) ? c.effort : '';
    const none = c?.effort_style === 'none';
    effort.disabled = none;
    const r = runOf(state.current), s = currentSession();
    const m = shortModel(modelOf(r, s) || (state.info?.config?.models?.driver || [])[0]);
    const pre = effort.querySelector('.sel-pre');
    if (pre) pre.textContent = m ? `${m} ·` : '';
    effort.title = none ? `${m}: this model has no effort setting` : `${m}: how hard it thinks, from the next request on`;
    effort.hidden = l;
  }

  function update() {
    root.hidden = !state.current || base() !== 'run';
    if (root.hidden) return;
    const l = live();
    const s = currentSession();
    const turns = runOf(state.current).events.filter((e) => e.type === 'end').length;
    root.classList.toggle('is-live', l);
    ta.placeholder = l ? 'A note for the agent: it reads it before its next step' : `Ask for the next thing in this task (turn ${turns + 1}, same folder). Type / for commands`;
    ta.setAttribute('aria-label', l ? 'Note for the agent' : 'Next request in this task');
    send.lastChild.textContent = l ? 'Send note' : 'Continue';
    send.setAttribute('aria-label', l ? 'Send note' : 'Continue');
    send.classList.toggle('primary', !runOf(state.current).pending.length);
    send.title = l ? 'Send the note (Ctrl+Enter)' : 'Continue this task (Ctrl+Enter)';
    if (state.current !== modeSession) { modeSession = state.current; modeTouched = false; }
    if (!modeTouched) mode.value = s?.mode || state.info?.config?.mode || 'ask';
    mode.disabled = l;
    mode.title = l ? 'This task’s permissions. A change applies from its next request, after this one ends.'
                   : 'This task’s permissions, from its next request on. The default for new tasks is in Settings.';
    syncEffort(l);
    sync();
  }

  return {
    root, update, input: ta,
    focus() { ta.focus(); },
    draft(text) { ta.value = text; grow(); sync(); ta.focus(); ta.setSelectionRange(text.length, text.length); },
  };
}

// A solid return arrow: the key the person would press.
const sendGlyph = () => icon('arrowUp', 'send-glyph');

export const focusComposer = () => (state.current ? el.dock?.focus() : document.getElementById('composer')?.focus());
export { stopCurrent };
