// The task workspace (docs/designs/app-v3.md, "Panes, Markdown and quieter states"): the header
// (name, state, actions) over a pane layout. The conversation is the main pane and always shows:
// anything waiting on the person at its top, then the thread (your requests and notes, the agent's
// answers, what it is doing now), then the composer. Steps, Technical, Files, Progress and Details
// are panes beside or below it (ui/panes.js). No new task starts here.
import { h, clear, button, duration, money, count, isLive, toMs, liveSeconds, clockTime, clip, basename, shortModel } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, run as runOf, currentSession, touch, modeLabel, memo, base, MODES, MODE_CHIP, promptGlyph } from '../store.js';
import { createSelect } from '../ui/select.js';
import { slashMenu, attachments } from '../ui/compose.js';
import { createPanes } from '../ui/panes.js';
import { readLayout, writeLayout } from '../ui/layout_store.js';
import { md } from '../ui/markdown.js';
import { openShortcuts } from '../ui/shortcuts.js';
import { get, post, enc } from '../api.js';
import { summarize } from '../summary.js';
import { toast, loadRun, refreshSessions, openSettings, togglePinnedSession, openTask, openNewTask } from '../app.js';
import { confirmSheet, openPreview, sheet } from './sheets.js';
import {
  verdictOf, planOf, lastEnd, totals, act, stopCurrent, addCheckpoint, removeRun, exportRun, menuButton,
  approvalCard, questionCard, termBlock, updateBlocks, tickBlocks, refreshContext, meterInfo, kTokens, skeleton, errorBox, fail, timeOf, taskName, copy,
} from './run.js';
import { stepsGroup, rowsFor, noteLine } from './steps.js';
import { createTechnical, detailsParts } from './technical.js';
import { drawFiles, hasFiles } from './files.js';
import { renderHome, takeGlide } from './home.js';
import { mountCapsule, drawCapsule, keyLabel, shortTime, doing } from './capsule.js';
import { artifactCard } from './artifacts.js';
import { createResearch, offerChip } from './research.js';

// The workspace modules (app-v4.md, section 6), in the order of Ctrl+1…5. Job 6 builds their real
// contents; until then each shows the nearest panel there was: Cost and context = the Context and
// Details panels, Changes = Files, Background = the background tasks and the processes, Log =
// Technical. Research (research-pane.md) and Progress stay dockable modules as before.
const PANES = [
  { id: 'cost', title: 'Cost and context', key: 'Ctrl+1' },
  { id: 'changes', title: 'Changes', key: 'Ctrl+2', empty: 'Nothing changed yet.' },
  { id: 'background', title: 'Background', key: 'Ctrl+3', empty: 'Nothing running in the background.' },
  { id: 'log', title: 'Log', key: 'Ctrl+4', home: 'bottom', empty: 'The run’s events appear here as it works.' },
  { id: 'research', title: 'Research', key: 'Ctrl+5' },
  { id: 'progress', title: 'Progress' },
];
// The app's tab names (state.tab, Alt+digits) and the older pane names, as modules. A layout saved
// with the older names keeps its arrangement under the new ones.
const ALIASES = { files: 'changes', usage: 'cost', context: 'cost', details: 'cost', technical: 'log', board: 'background', processes: 'background' };
// The steps live in the conversation now, so "activity" means the thread.
export const TAB_PANE = { ...ALIASES, progress: 'progress', research: 'research', cost: 'cost', changes: 'changes', background: 'background', log: 'log' };
// One right column, 340 px: Cost and context above; Changes below, with Background as a tab beside it.
const DEFAULT_LAYOUT = {
  left: { size: 340, cols: [] },
  right: { size: 340, cols: [{ grow: 1, groups: [{ tabs: ['cost'], active: 'cost', grow: 1 }, { tabs: ['changes', 'background'], active: 'changes', grow: 1 }] }] },
  bottom: { size: 256, cols: [] },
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
  el.home = h('div', { class: 'ec-scroll' });
  el.head = document.getElementById('strip-task');          // the collapsed title, in the bar
  el.toggles = document.getElementById('strip-panes');      // the Layout button, in the bar
  el.attn = h('div', { class: 'ws-attn', 'aria-live': 'polite' });
  el.thread = h('div', { class: 'thread', role: 'log', 'aria-label': 'Conversation' });
  // The large title (app-v4.md, section 4): the task's name at 28/34; past 40 px of scroll it
  // collapses into the bar. It is also the task's menu (pin, pause, stop, export…).
  el.title = h('h1', { class: 'ftitle' });
  el.badges = h('p', { class: 'ftitle-meta', hidden: true });
  el.titleBox = h('div', { class: 'ftitle-box' }, el.title, el.badges);
  el.scroll = h('div', { class: 'conv-scroll', onscroll: onScroll }, el.titleBox, el.thread);
  mountCapsule(document.getElementById('capsule'), document.getElementById('cap-layer'), {
    onJump: () => { el.scroll.scrollTo({ top: el.scroll.scrollHeight, behavior: calm() ? 'auto' : 'smooth' }); },
    onBackground: () => el.panes.reveal('background'),
    onChange: () => { headSig = ''; renderHead(); },
  });
  el.jump = h('button', { class: 'jump', type: 'button', hidden: true, onclick: () => { el.scroll.scrollTop = el.scroll.scrollHeight; } }, icon('arrowDown'), h('span', null, 'Jump to latest'));
  el.dock = dock();
  el.conv = h('section', { class: 'conv', 'aria-label': 'Conversation', tabindex: '-1' }, el.attn, el.scroll, el.jump, el.dock.root);
  el.panes = createPanes({
    main: el.conv, defaults: DEFAULT_LAYOUT, aliases: ALIASES, persist: writeLayout,
    panes: PANES.map((p) => ({ ...p, badge: BADGES[p.id], isEmpty: EMPTY[p.id] })),
    render: renderPane, onLayout: renderToggles,
  });
  // The saved layout is the server's ui.layout (ui/layout_store.js); it arrives after the first paint.
  readLayout().then((l) => { if (l) el.panes.adopt(l); });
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
  on(['tasks'], () => { renderHead(); if (!document.activeElement?.classList.contains('board-msg')) el.panes.refresh('background'); });
  on(['pending'], () => { renderAttention(); renderHead(); el.dock.update(); schedule(); });
  on(['delta'], () => { renderStream(); views.technical?.stream(); renderHead(); });
  on(['shell'], () => {
    updateBlocks(); schedule();
    if (el.panes.shown().includes('log')) views.technical?.sync();
    // A command sent to the background ends Background's empty state.
    if (el.panes.body('background').firstChild?.classList?.contains('pn-empty') && !EMPTY.background()) el.panes.refresh('background');
  });
  on(['sessions', 'runstatus'], () => { renderHead(); el.dock.update(); schedule(); });
  on(['view', 'current'], renderStripVisibility);
  on(['ctx'], () => { el.dock.update(); renderHead(); views.technical?.ctx(); el.panes.refresh('cost'); });
  on(['changes'], () => { if (shown) { el.panes.refresh('changes'); el.panes.rebuild(); } });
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
  if (base() !== 'run') { drawCapsule(null); return; }
  el.home.hidden = !!state.current;
  el.ws.hidden = !state.current;
  if (!state.current) { shown = null; drawCapsule(null); el.dock.update(); return drawHome(); }
  if (shown !== state.current) {
    shown = state.current;
    views.research?.destroy(); seenRes = 0;
    views = {}; cardFor.clear(); liveTerms.clear();
    el.stream = null; el.jump.hidden = true; headSig = '';
    el.head.classList.remove('shown');
  }
  const r = runOf(shown);
  renderHead();
  el.dock.update();
  glideComposer();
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
  if (!shown || base() !== 'run' || !state.current) { drawCapsule(null); return; }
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
  const name = taskName(goal);
  // The capsule: drawn from the run's real state each pass; it changes the page only when that does.
  loadTasks(shown);
  drawCapsule(capsuleOf(r, s, v, status, name, secs));
  // The clock ticks every second: only the hover facts change then, so focus and an open menu stay put.
  const start = r.events.find((e) => e.type === 'start');
  const title = [goal, v?.[1], facts.join(' · '), hoverFacts(r, s)].filter(Boolean).join('\n');
  const sig = JSON.stringify([shown, goal, status, handoverSig(), start?.admin === true, start?.sign_ins === true, start?.bot_checks === true, !!(s?.folder || s?.workdir), (state.pinnedSessions || []).includes(shown)]);
  if (sig === headSig && el.head.firstChild) { for (const b of [el.head, el.title]) { const x = b.querySelector('.menu-trigger'); if (x) x.title = title; } return; }
  headSig = sig;
  const id = shown;
  const folder = s?.folder || s?.workdir;
  const pinned = (state.pinnedSessions || []).includes(id);
  // The task's own actions. The bar no longer carries run buttons (app-v4.md, section 2): Pause,
  // Resume, Stop and Take over live here, Stop also on Ctrl+., Resume also on the paused capsule.
  const hv = handover?.on && isLive(status) ? handover : null;
  const items = () => [
    status === 'running' || status === 'waiting' ? ['Pause before the next step', () => act(id, 'pause')] : null,
    status === 'paused' ? ['Resume', () => act(id, 'unpause')] : null,
    status === 'stopped' ? ['Resume from where it stopped', () => act(id, 'resume')] : null,
    isLive(status) ? ['Stop the run', () => stopCurrent(), 'danger', { kbd: 'Ctrl+.' }] : null,
    hv ? [hv.paused ? 'Hand the PC back' : 'Take over the PC', () => post('/api/handover', { action: hv.paused ? 'resume' : 'pause' }).then(pollHandover, (e) => toast(e.message, 'error'))] : null,
    isLive(status) || hv ? '-' : null,
    [pinned ? 'Unpin from the list' : 'Pin to the top of the list', () => togglePinnedSession(id)],
    status ? ['Mark a checkpoint', () => addCheckpoint(id)] : null,
    folder ? ['Show the folder', () => post('/api/reveal', { path: folder }).catch(fail)] : null,
    status && !isLive(status) ? ['Export as Markdown', () => exportRun(id, 'md')] : null,
    status && !isLive(status) ? ['Export the event log (JSON)', () => exportRun(id, 'json')] : null,
    '-',
    ['Reset the layout', () => el.panes.reset()],
  ];
  // The bar's collapsed title and the large title open the same menu.
  clear(el.head, menuButton(name, items(), { icon: null, kind: 'fbar-tbtn', title, align: 'start' }));
  const big = menuButton(name, items(), { icon: null, kind: 'ftitle-btn', title, align: 'start' });
  big.querySelector('.menu-trigger').append(icon('chevronDown', 'ftitle-chev'));
  clear(el.title, big);
  // What this task may do beyond the defaults: said once, quietly, under the title.
  const badges = [
    start?.sign_ins === true ? h('span', { title: 'This task may type your saved sign-ins and codes' }, 'Sign-ins on') : null,
    start?.admin === true ? h('span', { title: 'This task may run administrator commands after your Yes in the Windows prompt' }, 'Administrator on') : null,
    start?.bot_checks === true ? h('span', { title: 'This task may solve CAPTCHAs and bot checks itself' }, 'Bot checks on') : null,
  ].filter(Boolean);
  clear(el.badges, badges);
  el.badges.hidden = !badges.length;
  document.title = `${name.slice(0, 60)} · cuse`;
}

// New task is an empty conversation (app-v4.md, section 2): on send, the centred composer glides
// to its resting place at the bottom (FLIP on --spring-smooth) as the run begins in the same view.
function glideComposer() {
  const from = takeGlide();
  if (!from || calm()) return;
  requestAnimationFrame(() => {
    const box = el.dock.root.getBoundingClientRect();
    if (!box.width) return;
    const dx = from.left + from.width / 2 - (box.left + box.width / 2), dy = from.top - box.top;
    const cs = getComputedStyle(document.documentElement);
    el.dock.root.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'none' }],
      { duration: parseFloat(cs.getPropertyValue('--dur-smooth')) || 0, easing: cs.getPropertyValue('--spring-smooth').trim() || 'ease-out' });
  });
}

const calm = () => document.documentElement.classList.contains('reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;

// The capsule's state from the run's real state (app-v4.md, section 3): the verdict, the pending
// requests and their cards, the last step, the background work and the hand-over.
function capsuleOf(r, s, v, status, name, secs) {
  if (!v) return null;
  const k = v[0];
  const tools = r.events.filter((e) => e.type === 'tool' && e.name !== 'finish' && e.name !== 'update_plan');
  const key = state.info?.config?.desktop?.handover_key || (handover?.on ? handover.key : '');
  if (k === 'need') {
    const cards = r.pending.map((q) => cardFor.get(q.id)).filter(Boolean);
    const q = r.pending[0];
    const line = !q ? v[1] : q.kind === 'question' ? 'It asks you something' : (cardFor.get(q.id)?.querySelector('.card-head h2')?.textContent || v[2]);
    return { kind: 'needs', cards, line, foot: `${name} · step ${tools.length + 1}` };
  }
  if (k === 'paused' || (k === 'work' && handover?.on && handover.paused)) {
    return { kind: 'paused', key: keyLabel(key), resume: status === 'paused' ? () => act(shown, 'unpause') : null };
  }
  if (k === 'work') {
    const live = r.stream?.tool;
    const last = tools[tools.length - 1];
    const text = live ? doing(live, {}) : last ? doing(last.name, last.args) : 'Starting';
    const glyph = summarize(live || last?.name || '', live ? {} : last?.args, '').icon;
    const bg = (r.tasks || []).filter((t) => ['running', 'waiting', 'blocked'].includes(t.state)).length
      + [...r.shells.values()].filter((sh) => sh.background && !sh.done).length;
    return { kind: 'running', glyph, text, step: Math.max(1, tools.length + (live ? 1 : 0)), bg };
  }
  if (k === 'done' || k === 'unsure' || k === 'doubt') {
    const end = lastEnd(r);
    return { kind: 'done', time: shortTime(end?.seconds ?? secs), key: `${shown}:${end?.seq ?? ''}` };
  }
  return { kind: 'stopped', word: 'Stopped' };
}

const iconBtn = (ic, label, fn, cls = '') => h('button', { class: `strip-btn ${cls}`.trim(), type: 'button', 'aria-label': label.replace(/ \(.*\)$/, ''), title: label, onclick: fn }, icon(ic));

// The one Layout button (app-v4.md, sections 2 and 6): every module with a tick when it is in the
// layout (choosing it shows or hides it), its key, and Reset layout.
function renderToggles() {
  if (!el.toggles) return;
  const items = [...PANES.map((p) => {
    const on = !!el.panes?.isOpen(p.id);
    const hint = on && el.panes.isFolded(p.id) ? 'Folded away while the window is this narrow' : '';
    return [p.title, () => (on ? el.panes.close(p.id) : el.panes.reveal(p.id, { focus: false })), '', { kbd: p.key, checked: on, hint }];
  }), '-', ['Reset layout', () => el.panes.reset()]];
  clear(el.toggles, menuButton('Layout', items, { iconOnly: true, icon: 'layout', title: 'Layout: show or hide modules' }));
}

/** Ctrl+1…5: the nth module shows (or comes to the front of its group), or hides when it shows. */
export function toggleModule(n) {
  const p = PANES.filter((x) => x.key)[n - 1];
  if (!p || !shown || !el.panes) return;
  if (el.panes.isOpen(p.id) && !el.panes.shown().includes(p.id)) el.panes.reveal(p.id, { focus: false });
  else el.panes.toggle(p.id);
}

/** The modules for the command palette (Ctrl+K): show or hide each, and Reset layout. */
export function layoutCommands() {
  if (!el.panes || !shown) return [];
  return [...PANES.map((p) => {
    const on = el.panes.isOpen(p.id);
    return [`${on ? 'Hide' : 'Show'} ${p.title}`, p.key ? p.key.replace('+', ' ') : '', () => (on ? el.panes.close(p.id) : el.panes.reveal(p.id, { focus: false }))];
  }), ['Reset layout', '', () => el.panes.reset()]];
}

function renderStripVisibility() {
  const onTask = base() === 'run' && !!state.current;
  el.head.hidden = !onTask; el.toggles.hidden = !onTask;
  if (onTask) renderToggles();
}

// --- attention: approvals and questions, fixed at the top of the conversation ---

function renderAttention() {
  if (!shown) return;
  const r = runOf(shown);
  for (const id of [...cardFor.keys()]) if (!r.pending.some((p) => p.id === id)) cardFor.delete(id);
  const cards = r.pending.map((q) => {
    if (!cardFor.has(q.id)) cardFor.set(q.id, q.kind === 'question' ? questionCard(q) : approvalCard(q));
    return cardFor.get(q.id);
  });
  const start = r.events.find((e) => e.type === 'start');
  const trusts = (start?.untrusted || []).filter((u) => !TRUST_DONE.has(`${shown}|${u.kind}|${u.digest}`)).map((u) => trustCard(shown, start, u));
  // Approvals and questions open from the capsule (app-v4.md, section 3); the project's trust
  // cards stay at the top of the conversation.
  clear(el.attn, trusts);
  el.attn.hidden = !trusts.length;
  if (cards.length > had) el.live.textContent = r.pending[0].kind === 'question' ? 'The agent asked you a question.' : 'The agent is waiting for your permission.';
  had = cards.length;
  renderHead();
}
let had = 0;                       // cards last shown, to announce a new one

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
let procCount = null;              // rows in the last answer, for Background's empty state
async function drawProcesses(body) {
  let rows;
  try { rows = await get('/api/processes'); procCount = rows.length; }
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
  procTimer = setTimeout(() => { if (el.panes.shown().includes('background') && body.isConnected) drawProcesses(body); }, 2000);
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
  if (id === shown) { renderHead(); el.panes.refresh('background'); }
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

// --- modules ---

// Background, until job 6 builds it: the run's background tasks, then the processes the agent started.
function drawBackground(body) {
  let board = body.querySelector(':scope > .bg-board'), procs = body.querySelector(':scope > .bg-procs');
  if (!board || !procs) { board = h('div', { class: 'bg-board' }); procs = h('div', { class: 'bg-procs' }); clear(body, board, procs); }
  clear(board, boardPane(shown));
  drawProcesses(procs);
}

// The header's count beside a module's name, and when a module shows its one-sentence empty state.
const BADGES = { changes: () => { const n = shown && runOf(shown).changes?.length; return n ? String(n) : ''; } };
const ready = () => !!shown && runOf(shown).load === 'ready';
const EMPTY = {
  changes: () => ready() && !hasFiles(runOf(shown)),
  background: () => {
    if (!ready()) return false;
    const r = runOf(shown);
    return Array.isArray(r.tasks) && !r.tasks.length && ![...r.shells.values()].some((sh) => sh.background) && procCount === 0;
  },
  log: () => ready() && !runOf(shown).events.length,
};

function renderPane(id, body) {
  if (!shown) { clear(body); return; }
  const r = runOf(shown);
  if (r.load !== 'ready') { clear(body, skeleton(4)); return; }
  const s = currentSession();
  if (id === 'progress') clear(body, progressSection(r, s));
  else if (id === 'cost') { const p = detailsParts(shown); clear(body, h('div', { class: 'ctx-pane' }, p.ctx, p.usage)); }
  else if (id === 'background') drawBackground(body);
  else if (id === 'changes') drawFiles(shown, body);
  else if (id === 'research') {
    if (!views.research) views.research = createResearch(shown);
    if (body.firstChild !== views.research.root) clear(body, views.research.root);
    views.research.draw();
  }
  else if (id === 'log') {
    if (!views.technical) views.technical = createTechnical(shown);
    if (body.firstChild !== views.technical.root) clear(body, views.technical.root);
    views.technical.draw();
  }
}

function inspect(seq) {
  el.panes.reveal('log', { focus: false });
  requestAnimationFrame(() => views.technical?.focus(seq));
}

let atBottom = true;
function onScroll() {
  const s = el.scroll;
  atBottom = s.scrollHeight - s.scrollTop - s.clientHeight < 48;
  // Past 40 px of scroll the large title collapses into the bar (app-v4.md, section 4).
  el.head.classList.toggle('shown', s.scrollTop > 40);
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
  if (el.panes.shown().includes('log')) views.technical?.sync();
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
    el.panes.refresh('progress'); el.panes.refresh('cost');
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
  const hadRetry = document.activeElement?.classList?.contains('fail-retry');
  const items = [];
  const ends = r.events.filter((e) => e.type === 'end');
  const lastEndEv = ends[ends.length - 1];
  // Steps sit between the messages like a log: consecutive ones fold into one "N steps" group.
  let group = [];
  let turnOpen = false;          // a turn began and no end has closed it yet
  const flush = (last, ofLastEnd = false) => {
    if (!group.length) return;
    items.push(...stepsOf(group, last && live, r, ofLastEnd && !live && v?.[0] === 'stop'));
    group = [];
  };
  const isStep = (e) => !['start', 'end', 'artifact'].includes(e.type) && !(e.type === 'user' && (e.follow_up || e.from_person)) && (e.type !== 'tool' || e.name !== 'finish');
  for (const e of r.events) {
    if (isStep(e)) { if (e.type !== 'user') group.push(e); continue; }
    flush(false, e === lastEndEv);
    if (e.type === 'start') { items.push(you(e.goal || s?.goal || '', null, e)); turnOpen = true; }
    else if (e.type === 'user' && e.follow_up) { items.push(you(e.request || e.content || '', null, e)); turnOpen = true; }
    else if (e.type === 'user' && e.from_person) items.push(you(String(e.content || '').replace(PERSON_NOTE, ''), 'note', e));
    else if (e.type === 'artifact') items.push(artifactCard(shown, e));
    else if (e.type === 'end') { items.push(outcome(r, s, e === lastEndEv && !live ? v : endVerdict(e), e, onPath, e === lastEndEv && !live)); turnOpen = false; }
  }
  flush(true, true);
  // A run stopped by the person has no end event: its last turn still says how it ended.
  if (!live && turnOpen && v && v[0] === 'stop') items.push(outcome(r, s, v, null, onPath, true));
  if (live) items.push(nowSection(r, s, v));
  for (const c of localCards.get(shown) || []) items.push(c);
  clear(el.thread, items);
  renderStream();
  if (hadRetry) el.thread.querySelector('.fail-retry')?.focus({ preventScroll: true });
  if (follow) el.scroll.scrollTop = el.scroll.scrollHeight;
}

// How an earlier turn ended, as verdictOf would say it of a run that ended there.
const endVerdict = (end) => verdictOf({ events: [end], pending: [], status: end.status }, { status: end.status, verified: end.verified });

const openGroups = new Map();     // task -> first seq of each group the person opened (or closed)
const allGroups = new Set();      // task:first seq of each long group shown in full

/**
 * A run of steps as it reads in the conversation: the agent's words before and after become
 * plain lines, the steps between them one group (closed: one mono line; open: one row each).
 */
function stepsOf(events, current, r, openIt = false) {
  let i = 0, j = events.length;
  while (i < j && events[i].type === 'assistant') i++;
  while (j > i && events[j - 1].type === 'assistant') j--;
  const said = (list) => list.map((e) => (e.message?.content || '').trim()).filter(Boolean).map(noteLine);
  const out = said(events.slice(0, i));
  const core = events.slice(i, j);
  if (core.some((e) => e.type === 'tool' && e.name !== 'update_plan')) {
    const key = core[0].seq;
    const mine = openGroups.get(shown) || new Map();
    openGroups.set(shown, mine);
    const gk = `${shown}:${key}`;
    out.push(stepsGroup({
      sid: shown, events: core, live: current, pending: r.pending.length, asks: r.pending, inspect,
      stream: current ? r.stream?.tool || null : null,
      open: mine.has(key) ? mine.get(key) : current || openIt,
      onToggle: (open) => mine.set(key, open),
      all: allGroups.has(gk), onAll: () => allGroups.add(gk),
    }));
  } else if (core.length) {
    // Notes and checkpoints with no step among them: plain lines.
    const rows = rowsFor(core, { sid: shown, inspect, pending: r.pending.length, asks: r.pending }).map((x) => x.el);
    if (rows.length) out.push(h('div', { class: 'srows flat' }, rows));
  }
  return out.concat(said(events.slice(j)));
}

/** Your turn: a prompt line, not a bubble. The glyph (a setting), then your words at 15/24. */
function you(text, kind, e) {
  const g = promptGlyph();
  const box = h('article', { class: `msg you${kind ? ` ${kind}` : ''}`, 'aria-label': kind === 'note' ? 'Your note' : 'You' },
    h('span', { class: 'pglyph', 'aria-hidden': 'true', hidden: !g }, g),
    h('div', { class: 'msg-text md' }, kind === 'note' ? h('span', { class: 'tag' }, 'note') : null, md(text)));
  // The time and actions sit under the prompt, shown on hover.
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

// The sentence a failed turn opens with, from how it stopped. Plain words; the exception string
// is never the headline (it is the block below).
function failWords(status, error) {
  const t = String(error || '');
  if (status === 'gave_up') return 'Cuse gave up: it could not find a way to finish.';
  if (status === 'out_of_budget') return 'Cuse stopped at its limit before it finished.';
  if (status === 'stopped') return 'You stopped it before it finished.';
  if (/\b429\b|rate.?limit|too many requests|quota/i.test(t)) return 'Cuse stopped because the model service is limiting requests.';
  if (/\b40[13]\b|unauthori[sz]ed|api key|authenticat/i.test(t)) return 'Cuse stopped because the model service did not accept its key.';
  if (/\b5\d\d\b|unavailable|overloaded|timed? ?out|connection|provider|network|\bdns\b|\bssl\b/i.test(t)) return 'Cuse stopped because the model service stopped answering.';
  if (/traceback|\bFile "|\b\w*Error\b|exception/i.test(t)) return 'Cuse stopped because of a bug in its own code.';
  return 'Cuse stopped because something went wrong.';
}

// Files this turn changed, as the summary under an answer finds them.
function turnOf(r, end) {
  if (!end) {
    let from = r.events.length;
    while (from > 0 && !['start', 'user'].includes(r.events[from - 1].type)) from--;
    return r.events.slice(Math.max(0, from - 1));
  }
  const endAt = r.events.indexOf(end);
  let from = endAt;
  while (from > 0 && !['start', 'user'].includes(r.events[from - 1].type)) from--;
  return r.events.slice(Math.max(0, from), endAt < 0 ? undefined : endAt);
}
const changedIn = (turn) => new Set(turn.filter((e) => e.type === 'tool' && e.ok !== false && CHANGES.test(e.name || '') && (e.args?.path || e.args?.dest)).map((e) => String(e.args.dest || e.args.path))).size;

/** The quiet mono line under an answer: tokens · cost · time, from the end event's own figures. */
function endedLine(end, extra = []) {
  if (!end) return null;
  const u = end.usage || {};
  const tokens = (u.prompt || 0) + (u.completion || 0);
  const parts = [...extra, tokens ? `${count(tokens)} tokens` : null, u.cost != null ? money(u.cost) : null, end.seconds != null ? shortTime(end.seconds) : null].filter(Boolean);
  return parts.length ? h('p', { class: 'ended' }, parts.join(' · ')) : null;
}

const focusedFail = new Set();     // ends whose Retry already took the focus once

/** A turn that stopped: one plain sentence, Retry and Copy error, then the real error in a mono block. */
function failure(r, s, end, status, onPath, last = true) {
  const error = String(end?.error || '').trim();
  const sentence = failWords(status, error);
  const changed = changedIn(turnOf(r, end));
  const why = status === 'error'
    ? `${changed ? `${changed} file${changed === 1 ? '' : 's'} it changed stay${changed === 1 ? 's' : ''} as they are.` : 'Nothing was changed.'} Retry carries on from where it stopped.`
    : status === 'stopped' ? 'Resume carries on from where it was.' : '';
  const actions = [];
  if (!last) { if (error) actions.push(button('Copy error', () => copy(error), { kind: 'quiet' })); }
  else if (status === 'stopped') actions.push(button('Resume', () => act(shown, 'resume'), { kind: 'primary' }));
  else if (status === 'out_of_budget') actions.push(button('Continue with more', () => el.dock.draft('Carry on from where you stopped and finish the goal.'), { kind: 'primary' }), button('Change the limits', () => openSettings('limits'), { kind: 'quiet' }));
  else {
    const retry = button('Retry', () => act(shown, 'resume'), { kind: 'primary' });
    retry.classList.add('fail-retry');
    actions.push(retry, button('Copy error', () => copy(error || sentence), { kind: 'quiet' }));
    const key = `${shown}:${end?.seq ?? 'x'}`;
    if (!focusedFail.has(key)) {
      focusedFail.add(key);
      requestAnimationFrame(() => { const a = document.activeElement; if (!a || a === document.body || a === el.scroll) retry.focus({ preventScroll: true }); });
    }
  }
  // The real error: the first three lines, the rest on request.
  let block = null;
  if (error) {
    const lines = error.split('\n');
    const rest = lines.length - 3;
    const pre = h('pre', { class: 'errtext mono' }, lines.slice(0, 3).join('\n'));
    let open = false;
    const more = rest > 0 ? h('button', { class: 'more', type: 'button', 'aria-expanded': 'false', onclick: () => {
      open = !open;
      pre.textContent = (open ? lines : lines.slice(0, 3)).join('\n');
      more.textContent = open ? 'Show less' : `Show ${rest} more line${rest === 1 ? '' : 's'}`;
      more.setAttribute('aria-expanded', String(open));
    } }, `Show ${rest} more line${rest === 1 ? '' : 's'}`) : null;
    block = h('div', { class: 'errbox', role: 'group', 'aria-label': 'The error' }, pre, more);
  }
  const steps = end?.steps;
  return [
    h('div', { class: 'fail-head' }, h('span', { class: 'fdot bad', 'aria-hidden': 'true' }), h('p', null, sentence)),
    why ? h('p', { class: 'fail-why' }, why) : null,
    end?.answer && status !== 'error' ? h('div', { class: 'fail-said msg-text md' }, md(end.answer, { onPath })) : null,
    actions.length ? h('div', { class: 'actions' }, actions) : null,
    block,
    endedLine(end, steps ? [`${steps} step${steps === 1 ? '' : 's'}`] : []),
  ];
}

/**
 * How a turn ended. Done: the answer, then one quiet line. May be wrong: the mark, the reasons, the
 * answer. Stopped, failed, out of budget: the plain sentence first (failure above).
 */
function outcome(r, s, v, end, onPath, last) {
  const kind = v?.[0] || 'stop';
  const status = end?.status || r.status || s?.status;
  const planned = status === 'plan' || end?.status === 'plan';
  const reason = kind === 'doubt' ? v[2] : '';
  const next = [];
  // Plan mode (claude-code-adoption.md, 5): the answer is the plan. Approve is a follow-up on the same
  // session (every tool, plan mode off); Change is the box below.
  if (last && planned) next.push(button('Approve', async () => {
    try { await post(`/api/sessions/${enc(state.current)}/follow_up`, { text: 'Approved: carry out the plan.' }); refreshSessions(); atBottom = true; } catch (e) { fail(e); }
  }, { icon: 'check', kind: 'primary' }));
  else if (last && kind === 'unsure') next.push(button('Ask it to verify', () => el.dock.draft('Check your answer against the goal, step by step, and show the evidence for each part.'), { icon: 'check', kind: 'primary' }));
  else if (last && kind === 'doubt') next.push(button('Ask it to fix this', () => el.dock.draft(`An independent check did not confirm the result:\n${reason}\nFix this, then verify the result again.`), { icon: 'send', kind: 'primary' }));
  const unsure = kind === 'unsure' || kind === 'doubt';
  const stopped = kind === 'stop' && !planned;
  return h('article', { class: `turn endturn k-${kind}${unsure ? ' unconfirmed' : ''}`, 'aria-label': 'How it ended' },
    stopped ? failure(r, s, end, status, onPath, last) : [
      // May be wrong: the mark and the reasons stay; this is what tells the person to look.
      unsure ? h('p', { class: 'flag' }, h('span', { class: 'fdot needs', 'aria-hidden': 'true' }), v[1]) : null,
      unsure ? h('p', { class: 'flag-why' }, kind === 'doubt' ? 'Not confirmed by the check:' : v[2]) : null,
      kind === 'doubt' ? h('ul', { class: 'verdict-reasons' }, reason.split('\n').map((x) => x.trim()).filter(Boolean).map((x) => h('li', null, x))) : null,
      planned ? h('p', { class: 'note' }, 'This is a plan. Nothing has been changed. Approve it, or write what to change below.') : null,
      end?.answer ? h('div', { class: 'msg-text md answer' }, md(end.answer, { onPath })) : null,
      !end?.answer && !end?.error ? h('p', { class: 'note' }, 'The run ended without an answer.') : null,
      endedLine(end),
      last ? summaryFoot(r, end, onPath) : null,
      next.length ? h('div', { class: 'next-row' }, next) : null,
    ]);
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

// What is going on now, kept to what the steps do not already say: the agent's words as they
// stream, a command's live terminal, and the hand-back line while paused. The step it is on is the
// live row of the open group.
function nowSection(r, s, v) {
  el.stream = h('p', { class: 'now-voice', hidden: true, 'aria-hidden': 'true' });
  el.nowAge = null; el.nowLast = null;
  // A command running now gets its terminal here; finished ones live in Technical.
  const running = [...r.shells].filter(([, sh]) => !sh.done);
  for (const call of [...liveTerms.keys()]) if (!running.some(([c]) => c === call)) liveTerms.delete(call);
  const terms = running.map(([call, sh]) => {
    if (!liveTerms.has(call)) liveTerms.set(call, termBlock({ sid: shown, call, shell: sh }));
    return liveTerms.get(call).root;
  });
  return h('div', { class: `nowbox k-${v[0]}`, 'aria-label': 'What it is doing now' },
    v[0] === 'paused' ? h('p', { class: 'handback' }, `Paused. ${v[2]}`) : null,
    el.stream,
    terms.length ? h('div', { class: 'now-terms' }, terms) : null);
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
    onclick: () => el.panes.reveal('cost'),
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
  const ta = h('textarea', { class: 'dock-input', rows: 1, id: 'composer-continue' });
  // The model, as a short chip ("flash"); with an effort chosen it reads "flash · High". Its list sets the effort.
  const effort = createSelect('Model and effort for the next request', EFFORTS, '', { cls: 'effort-pick quiet-pick dock-chip', prefix: ' ' });
  let effortSession = null, effortTouched = false;
  const drafts = new Map();
  const markEffort = () => { effort.classList.toggle('is-default', !effort.value); };
  effort.addEventListener('change', () => { effortTouched = true; markEffort(); });
  // This task's permission mode, as a short chip ("ask first"): a choice here applies to this task
  // from its next request on (follow_up's `mode`, checked by the server as for a new run).
  const mode = createSelect('This task’s permissions', MODES.map(([k, label, hint]) => [k, MODE_CHIP[k] || label, `${label}. ${hint || ''}`.trim()]), '', { cls: 'dock-mode quiet-pick dock-chip bordered' });
  let modeSession = null, modeTouched = false;
  mode.addEventListener('change', () => { modeTouched = true; });
  // Send: a white button with an arrow. Enter sends, Shift+Enter is a new line.
  const send = h('button', { class: 'dock-send', type: 'button', 'aria-keyshortcuts': 'Enter', onclick: () => submit() },
    sendGlyph(), h('span', { class: 'sr-only' }, 'Continue'));
  const g = promptGlyph();
  const glyphEl = h('span', { class: 'dock-glyph pglyph', 'aria-hidden': 'true', hidden: !g }, g);
  // A "/" at the start lists the app's commands and the person's own (compose.js); files and
  // images are attached with the paperclip, by dropping or by pasting.
  const menu = slashMenu(ta, { local: COMMANDS, onLocal: () => submit() });
  const offer = offerChip();          // research-pane.md 6: "Continue from" what the person did in the pane
  const att = attachments({ workdir: () => currentSession()?.workdir || currentSession()?.folder || '', onError: (t) => toast(t, 'error') });
  const root = h('div', { class: 'dock', role: 'region', 'aria-label': 'Write to this task' },
    menu.root,
    h('div', { class: 'dock-box composer' },
      att.chips,
      h('div', { class: 'dock-row' }, glyphEl, h('div', { class: 'dock-field' }, ta), att.button, att.input, mode, effort, send)),
    h('div', { class: 'dock-under' }, offer.el));
  att.wire(root);
  const grow = () => { ta.style.height = 'auto'; ta.style.height = `${Math.min(ta.scrollHeight, 220)}px`; };
  const sync = () => { send.classList.toggle('live', !!ta.value.trim()); };
  ta.addEventListener('input', () => { grow(); sync(); });
  ta.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); submit(); }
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
    finally { busy = false; send.disabled = false; sync(); }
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
    effort.disabled = none || l;
    const r = runOf(state.current), s = currentSession();
    const m = shortModel(modelOf(r, s) || (state.info?.config?.models?.driver || [])[0]);
    const pre = effort.querySelector('.sel-pre');
    if (pre) pre.textContent = m ? (effort.value ? `${m} ·` : m) : '';
    markEffort();
    effort.title = none ? `${m}: this model has no effort setting` : `${m}: how hard it thinks, from the next request on`;
  }

  function update() {
    root.hidden = !state.current || base() !== 'run';
    if (root.hidden) return;
    const l = live();
    const s = currentSession();
    root.classList.toggle('is-live', l);
    ta.placeholder = l ? 'Send a note to the agent' : 'Ask a follow-up';
    ta.setAttribute('aria-label', l ? 'Note for the agent' : 'Next request in this task');
    send.lastChild.textContent = l ? 'Send note' : 'Continue';
    send.setAttribute('aria-label', l ? 'Send note' : 'Continue');
    send.title = l ? 'Send the note (Enter)' : 'Send (Enter)';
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
