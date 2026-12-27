// The task workspace (internal notes, "Panes, Markdown and quieter states"): the header
// (name, state, actions) over a pane layout. The conversation is the main pane and always shows:
// anything waiting on the person at its top, then the thread (your requests and notes, the agent's
// answers, what it is doing now), then the composer. Steps, Technical, Files, Progress and Details
// are panes beside or below it (ui/panes.js). No new task starts here.
import { pixelGrid } from '../ui/grid.js';
import { h, clear, button, duration, money, count, isLive, toMs, liveSeconds, clockTime, basename, shortModel } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, run as runOf, currentSession, touch, modeLabel, memo, base, MODES, MODE_CHIP, promptGlyph } from '../store.js';
import { createSelect } from '../ui/select.js';
import { liveMode } from '../ui/livemode.js';
import { splitLater, slashMenu, attachments, microphone, insertAt } from '../ui/compose.js';
import { createPanes } from '../ui/panes.js';
import { readLayout, writeLayout } from '../ui/layout_store.js';
import { md } from '../ui/markdown.js';
import { openShortcuts } from '../ui/shortcuts.js';
import { get, post, enc } from '../api.js';
import { armKey } from '../ui/gesture.js';
import { summarize } from '../summary.js';
import { toast, loadRun, refreshSessions, modeChanged, openSettings, togglePinnedSession, openTask, openNewTask } from '../app.js';
import { confirmSheet, openPreview, sheet } from './sheets.js';
import {
  verdictOf, planOf, lastEnd, totals, act, stopCurrent, addCheckpoint, removeRun, exportRun, menuButton,
  approvalCard, questionCard, termBlock, updateBlocks, tickBlocks, refreshContext, followContext, skeleton, errorBox, fail, timeOf, taskName, copy,
} from './run.js';
import { stepsGroup, rowsFor, noteLine } from './steps.js';
import { detailsParts, budgetPane } from './technical.js';
import { leftBehind, whyEnded, failWords } from '../ui/left.js';
import {
  drawCost, drawChanges, changesTools, changesCount, changesEmpty, drawBackground, bgCount, bgEmpty, pollProcs, createLog,
  openCompact, openDetails, openFiles, openProcesses,
} from './modules.js';
import { renderHome, takeGlide } from './home.js';
import { mountCapsule, drawCapsule, keyLabel, shortTime, doing } from './capsule.js';
import { artifactCard } from './artifacts.js';
import { createResearch, offerChip } from './research.js';
import { loadFamily, familyCount, forkPoints, switcher, openTree } from './family.js';
import { createStrip } from './bgstrip.js';
import { createAside } from './aside.js';
import { mountScreen, showScreen, screenInto, screenClosed, screenLayout, screenCapsule, toggleStage, growFromThumb } from './screen.js';

// The workspace modules (app-v4.md, section 6), in the order of Ctrl+1…6, drawn by views/modules.js
// and views/screen.js. What the old panels had beyond them is in Ctrl+K: the run's files and
// outputs (Files), Run details (Details), Compact the context, and every process cuse started
// (Processes). Screen (6a) is the run's live browser; Research (research-pane.md) is the person's
// browser workspace (tabs, address, searches, crawls, data) and stays a module, now on Ctrl+6.
// Progress stays a dockable module as before.
const PANES = [
  { id: 'cost', title: 'Cost and context', key: 'Ctrl+1' },
  { id: 'changes', title: 'Changes', key: 'Ctrl+2', empty: 'Nothing changed yet.' },
  { id: 'background', title: 'Background', key: 'Ctrl+3', empty: 'Nothing running in the background.' },
  { id: 'log', title: 'Log', key: 'Ctrl+4', home: 'bottom', empty: 'The run’s events appear here as it works.' },
  { id: 'screen', title: 'Screen', key: 'Ctrl+5', first: 'right', onDouble: () => toggleStage() },
  { id: 'research', title: 'Research', key: 'Ctrl+6' },
  { id: 'progress', title: 'Progress' },
];
// The app's tab names (state.tab, Alt+digits) and the older pane names, as modules. A layout saved
// with the older names keeps its arrangement under the new ones.
const ALIASES = { files: 'changes', usage: 'cost', context: 'cost', details: 'cost', technical: 'log', board: 'background', processes: 'background' };
// The steps live in the conversation now, so "activity" means the thread.
export const TAB_PANE = { ...ALIASES, progress: 'progress', research: 'research', screen: 'screen', cost: 'cost', changes: 'changes', background: 'background', log: 'log' };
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
    onThumb: () => growFromThumb(),
    onChange: () => { headSig = ''; renderHead(); },
  });
  el.jump = h('button', { class: 'jump', type: 'button', hidden: true, onclick: () => { el.scroll.scrollTop = el.scroll.scrollHeight; } }, icon('arrowDown'), h('span', null, 'Jump to latest'));
  el.aside = createAside({ sid: () => state.current });
  el.dock = dock();
  el.conv = h('section', { class: 'conv', 'aria-label': 'Conversation', tabindex: '-1' }, el.attn, el.scroll, el.jump, el.dock.root, el.aside.root);
  // Esc closes the side chat from anywhere, unless a menu or a sheet has it first.
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && el.aside.isOpen() && !document.querySelector('.sel-pop, .menu-pop, .tree-pop, .scrim')) { ev.preventDefault(); el.aside.close(); }
  });
  el.panes = createPanes({
    main: el.conv, defaults: DEFAULT_LAYOUT, aliases: ALIASES, persist: writeLayout,
    panes: PANES.map((p) => ({ ...p, badge: BADGES[p.id], tools: TOOLS[p.id], isEmpty: EMPTY[p.id] })),
    render: renderPane, onLayout: () => { renderToggles(); screenLayout(); },
    onClose: (id) => { if (id === 'screen') screenClosed(); },
  });
  // The saved layout is the server's ui.layout (ui/layout_store.js); it arrives after the first paint.
  readLayout().then((l) => { if (l) el.panes.adopt(l); });
  el.live = h('div', { class: 'sr-only', 'aria-live': 'polite', 'aria-atomic': 'true' });
  el.ws = h('section', { class: 'ws', 'aria-label': 'Task' }, el.panes.root);
  el.ws.prepend(pixelGrid(el.ws));       // the New task screen's grid, behind the conversation and the panels
  mountScreen({ panes: el.panes, ws: el.ws, onChange: () => { renderHead(); schedule(); } });
  root.append(el.home, el.ws, el.live);

  let lastPlace = null;
  on(['current', 'view'], (st, keys) => { if (!keys.has('current') && base() === lastPlace) return; lastPlace = base(); render(); });
  on(['tab'], () => reveal(state.tab));
  on(['research'], () => views.research?.refresh());     // a crawl's progress, the person's research
  on(['techTab'], () => views.log?.draw());
  on(['events'], onEvents);
  // A message being typed to a sub-agent is not wiped by the next live row (modules.js checks).
  on(['tasks'], () => { renderHead(); el.panes.refresh('background'); });
  on(['pending'], () => { renderAttention(); renderHead(); el.dock.update(); schedule(); });
  on(['delta'], () => { renderStream(); views.log?.stream(); renderHead(); });
  on(['shell'], () => {
    updateBlocks(); schedule();
    if (el.panes.shown().includes('log')) views.log?.sync();
    // A command sent to the background shows in Background (and ends its empty state).
    el.panes.refresh('background');
  });
  on(['sessions', 'runstatus'], (st, keys) => { renderHead(); el.dock.update(); schedule(); if (keys.has('runstatus')) refetchFamily(); });
  on(['view', 'current'], renderStripVisibility);
  on(['ctx'], () => { el.dock.update(); renderHead(); el.panes.refresh('cost'); });
  on(['changes'], () => { if (shown) el.panes.refresh('changes'); });
  on(['info'], () => { if (base() === 'run' && !state.current) drawHome(); });
  setInterval(tickBlocks, 1000);
  // Background's times tick each second, and its processes are asked for again every 2 s.
  setInterval(() => {
    if (!shown || runOf(shown).load !== 'ready') return;
    if (el.panes.shown().includes('background')) pollProcs(() => el.panes.refresh('background'));
    el.panes.refresh('background');
  }, 1000);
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
  if (!state.current) { shown = null; showScreen(null); drawCapsule(null); el.dock.update(); return drawHome(); }
  if (shown !== state.current) {
    if (shown) newMark.delete(shown);   // a task left behind drops its "New" line
    shown = state.current;
    showScreen(shown);
    views.research?.destroy(); views.log?.destroy(); seenRes = 0;
    views = {}; cardFor.clear(); liveTerms.clear();
    el.stream = null; el.jump.hidden = true; headSig = '';
    el.head.classList.remove('shown');
    el.aside.sync();
    loadFamily(shown, () => { if (shown) { headSig = ''; renderHead(); schedule(); } });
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
  requestAnimationFrame(() => {
    el.scroll.scrollTop = y != null ? y : el.scroll.scrollHeight;
    landOnBranch();
  });
}

// --- forks (side-chats-forks-tasks.md, part 3) ---

let branchAnchor = null;           // { sid, seq, top }: the prompt the person switched branches on, and where it sat

/** Open a sibling in place; the prompt they switched on stays where it was on screen. */
async function openBranch(node, seq = null) {
  if (!node || node.id === shown) return;
  const target = runOf(node.id);
  if (!target.family && runOf(shown).family) target.family = runOf(shown).family;   // the same family: no second fetch
  const wrap = seq != null ? el.thread.querySelector(`.you-wrap[data-seq="${seq}"]`) : null;
  branchAnchor = wrap ? { sid: node.id, seq, top: wrap.getBoundingClientRect().top - el.scroll.getBoundingClientRect().top } : null;
  try { await loadRun(node.id); } catch { /* the view shows its own error */ }
  openTask(node.id);
}

function landOnBranch() {
  const a = branchAnchor;
  if (!a || a.sid !== shown) return;
  const wrap = el.thread.querySelector(`.you-wrap[data-seq="${a.seq}"]`);
  if (!wrap) return;
  branchAnchor = null;
  el.scroll.scrollTop += wrap.getBoundingClientRect().top - el.scroll.getBoundingClientRect().top - a.top;
}

let famTimer = 0;
/** A fork's status changed: ask again (once a second at most), so the switcher and Tree stay true. */
function refetchFamily() {
  if (!shown || !runOf(shown).family || famTimer) return;
  famTimer = setTimeout(() => {
    famTimer = 0;
    if (shown) loadFamily(shown, () => { headSig = ''; renderHead(); schedule(); }, true);
  }, 1000);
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
  const sig = JSON.stringify([shown, goal, status, handoverSig(), start?.admin === true, start?.sign_ins === true, start?.bot_checks === true, !!(s?.folder || s?.workdir), (state.pinnedSessions || []).includes(shown), familyCount(shown)]);
  if (sig === headSig && el.head.firstChild) { for (const b of [el.head, el.title]) { const x = b.querySelector('.menu-trigger'); if (x) x.title = title; } return; }
  headSig = sig;
  const id = shown;
  const folder = s?.folder || s?.workdir;
  const pinned = (state.pinnedSessions || []).includes(id);
  // The task's own actions. The bar no longer carries run buttons (app-v4.md, section 2): Pause,
  // Resume, Stop and Take over live here, Stop also on Ctrl+Shift+., Resume also on the paused capsule.
  const hv = handover?.on && isLive(status) ? handover : null;
  const items = () => [
    status === 'running' || status === 'waiting' ? ['Pause before the next step', () => act(id, 'pause')] : null,
    status === 'paused' ? ['Resume', () => act(id, 'unpause')] : null,
    status === 'stopped' ? ['Resume from where it stopped', () => act(id, 'resume')] : null,
    isLive(status) ? ['Stop the run', () => stopCurrent(), 'danger', { kbd: 'Ctrl+Shift+.' }] : null,
    hv ? [hv.paused ? 'Hand the PC back' : 'Take over the PC', () => post('/api/handover', { action: hv.paused ? 'resume' : 'pause' }).then(pollHandover, (e) => toast(e.message, 'error'))] : null,
    isLive(status) || hv ? '-' : null,
    [pinned ? 'Unpin from the list' : 'Pin to the top of the list', () => togglePinnedSession(id)],
    status ? ['Mark a checkpoint', () => addCheckpoint(id)] : null,
    ['Tree', () => openTree((el.head.classList.contains('shown') ? el.head : el.title).querySelector('.menu-trigger') || el.head, id, (n) => openBranch(n)), '', { hint: familyCount(id) > 1 ? `${familyCount(id)} branches` : 'No branches yet' }],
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
  // The person took over the run's browser (app-v4.md 6a): their turn, so amber, with Hand back.
  const sc = screenCapsule();
  if (sc.taken && isLive(status)) return { kind: 'taken', thumb: sc.thumb, give: sc.give };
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
    // The same count as Background's header: sub-agents, background commands and processes still going.
    const bg = bgCount(shown);
    return { kind: 'running', glyph, text, step: Math.max(1, tools.length + (live ? 1 : 0)), bg, thumb: sc.thumb };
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
  }), ['Reset layout', '', () => el.panes.reset()],
  // What the old panels had beyond the modules (Files, Details, Context, Processes).
  ['Show the run’s files and outputs', '', () => openFiles(shown)],
  ['Show the run details', '', () => openDetails(shown)],
  ['Compact the context', '', () => openCompact(shown)],
  ['Show every process cuse started', '', () => openProcesses()]];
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
      const btn = ev.currentTarget;                     // null after the await
      btn.disabled = true;
      try { await post('/api/trust', { folder: u.folder, kind: u.kind, digest: u.digest }); toast(`Trusted. The ${what} run from the next task in this folder.`); close(); }
      catch (e) { toast(e.message, 'error'); btn.disabled = false; }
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

// --- background tasks (W21): loaded once per run for the capsule's count and Background ---

const tasksLoading = new Set();
async function loadTasks(id) {
  const r = runOf(id);
  if (r.tasks !== null || tasksLoading.has(id)) return;
  tasksLoading.add(id);
  try { r.tasks = await get(`/api/sessions/${enc(id)}/tasks`); } catch { r.tasks = []; }
  tasksLoading.delete(id);
  if (id === shown) { renderHead(); el.panes.refresh('background'); }
}

// --- modules (views/modules.js) ---

// The header's count beside a module's name, its header tools, and when it shows its one-sentence empty state.
const BADGES = {
  changes: () => { const n = changesCount(shown); return n ? String(n) : ''; },
  background: () => { const n = bgCount(shown); return n ? String(n) : ''; },
};
const TOOLS = {
  changes: () => changesTools(shown, () => el.panes.refresh('changes')),
  log: () => views.log?.tools() || null,
};
const ready = () => !!shown && runOf(shown).load === 'ready';
const EMPTY = {
  changes: () => ready() && changesEmpty(shown),
  background: () => ready() && bgEmpty(shown),
  log: () => ready() && !runOf(shown).events.length,
};

function renderPane(id, body) {
  if (!shown) { clear(body); return; }
  const r = runOf(shown);
  if (r.load !== 'ready') { clear(body, skeleton(4)); return; }
  const s = currentSession();
  const again = () => el.panes.refresh(id);
  if (id === 'progress') clear(body, progressSection(r, s));
  else if (id === 'cost') drawCost(shown, body);
  else if (id === 'background') { loadTasks(shown); drawBackground(shown, body, again); }
  else if (id === 'changes') drawChanges(shown, body, again);
  else if (id === 'screen') screenInto(body);
  else if (id === 'research') {
    if (!views.research) views.research = createResearch(shown);
    if (body.firstChild !== views.research.root) clear(body, views.research.root);
    views.research.draw();
  }
  else if (id === 'log') {
    if (!views.log) views.log = createLog(shown, again);
    if (body.firstChild !== views.log.root) clear(body, views.log.root);
    views.log.draw();
  }
}

function inspect(seq) {
  el.panes.reveal('log', { focus: false });
  requestAnimationFrame(() => views.log?.focus(seq));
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
  for (; seenCtx < r.events.length; seenCtx++) {
    if (['end', 'compaction'].includes(r.events[seenCtx].type)) again = true;
    else if (r.events[seenCtx].type === 'assistant') followContext(shown);
  }
  if (again) refreshContext(shown); else el.dock.update();
  if (el.panes.shown().includes('log')) views.log?.sync();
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

// "New": what the agent said while the person was away (another app, another task) gets a line
// above it. seenTo is the last seq read with the window in front; newMark the seq the line sits
// above, kept until the person leaves this task or answers.
const seenTo = new Map();         // task -> last event seq seen
const newMark = new Map();        // task -> seq of the first message that came while away
const present = () => !document.hidden && document.hasFocus();
const saysSomething = (e) => (e.type === 'assistant' && (e.message?.content || '').trim()) || e.type === 'end' || e.type === 'artifact';
function markNew(r) {
  const last = r.events.length ? r.events[r.events.length - 1].seq : 0;
  if (!present()) { if (!seenTo.has(shown)) seenTo.set(shown, last); return; }
  const from = seenTo.get(shown);
  if (from != null && !newMark.has(shown)) {
    const first = r.events.find((e) => e.seq > from && saysSomething(e));
    if (first) newMark.set(shown, first.seq);
  }
  // The person answering puts the line behind them.
  const m = newMark.get(shown);
  if (m != null && r.events.some((e) => e.seq > m && e.type === 'user' && (e.follow_up || e.from_person))) newMark.delete(shown);
  seenTo.set(shown, last);
}
const newLine = () => h('div', { class: 'new-line', role: 'separator', 'aria-label': 'New messages' }, h('span', null, 'New'));
// Coming back to the window draws the line at once.
addEventListener('focus', () => { if (shown) schedule(); });
document.addEventListener('visibilitychange', () => { if (!document.hidden && shown) schedule(); });

function renderThread() {
  const s = currentSession();
  const r = runOf(shown);
  markNew(r);
  const mark = newMark.get(shown);
  let marked = false;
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
    if (!marked && mark != null && e.seq >= mark) { flush(false); items.push(newLine()); marked = true; }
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
  // Where branches part: `‹ 2/3 ›` under the prompt they were cut at (views/family.js).
  const point = !kind && e?.seq != null ? forkPoints(shown).get(e.seq) : null;
  return h('div', { class: 'you-wrap', dataset: e?.seq != null ? { seq: String(e.seq) } : {} }, box, promptActions(text, kind === 'note' ? null : e),
    point ? switcher(point, (n) => openBranch(n, e.seq)) : null);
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
  ta.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); armKey(ev, run); run.click(); } });
  setTimeout(() => { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }, 50);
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
  const error = whyEnded(end);
  const sentence = failWords(status, error, !end && !!s?.cut_off);
  const why = status === 'error'
    ? `${leftBehind(turnOf(r, end))} Retry carries on from where it stopped.`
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
  // Plan mode (internal notes, 5): the answer is the plan. Approve is a follow-up on the same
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

// /context in the composer: Cost and context's own view, in the thread.
function contextPane() {
  const body = h('div', { class: 'cmd-ctx' });
  drawCost(shown, body);
  return body;
}

// --- the composer: a note to a running task, or the next request in this task ---

// --- commands in the chat: typed into the composer, answered here, never sent to the agent ---

const COMMANDS = [
  ['/usage', 'Where the budget went: context, spend limit, by source, today and this week'],
  ['/cost', 'What this task cost, and how full the context is'],
  ['/context', 'How full the context is; drop or compact'],
  ['/help', 'The commands you can type here'],
  ['/commands', 'Your own commands, from commands/ folders'],
];
// The commands' own screen (prompt-diffs-screens.md, 6): one sheet with tabs, not a card in the thread.
const CMD_TABS = [['usage', 'Usage'], ['context', 'Context'], ['help', 'Help'], ['commands', 'Commands']];
const TAB_OF = { '/usage': 'usage', '/cost': 'context', '/context': 'context', '/help': 'help', '/commands': 'commands' };

function tabBody(tab, sid) {
  if (tab === 'usage') return h('div', { class: 'cmd-usage' }, budgetPane(sid), detailsParts(sid).usage);
  if (tab === 'context') return contextPane();
  if (tab === 'help') {
    return h('div', null, h('dl', { class: 'cmd-help' }, COMMANDS.map(([c, what]) => h('div', null, h('dt', { class: 'mono' }, c), h('dd', null, what)))),
      h('p', { class: 'small muted' }, 'These run here and are not sent to the agent. Anything else you type is sent as usual.'));
  }
  const box = h('div', { class: 'cmd-help' }, h('p', { class: 'small muted' }, 'Loading…'));
  get('/api/commands').then((rows) => {
    rows = Array.isArray(rows) ? rows : [];
    clear(box, rows.length
      ? [h('dl', { class: 'cmd-help' }, rows.map((c) => h('div', null, h('dt', { class: 'mono' }, `/${c.name}${c.hint ? ` ${c.hint}` : ''}`),
        h('dd', null, c.description || '', c.level ? h('span', { class: 'cmd-level' }, c.level) : null))))]
      : [h('p', { class: 'small muted' }, 'No custom commands yet. Put a markdown file in a commands/ folder to make one.')]);
  }, () => clear(box, [h('p', { class: 'small muted' }, 'The custom commands could not be read.')]));
  return box;
}

function commandSheet(cmd) {
  const sid = shown;
  let at = TAB_OF[cmd] || 'usage';
  let s = null;
  const tabs = h('div', { class: 'cmd-tabs', role: 'tablist', 'aria-label': 'Session facts' });
  const panel = h('div', { class: 'cmd-tabpanel', role: 'tabpanel' });
  const go = (step) => { const i = CMD_TABS.findIndex(([k]) => k === at); at = CMD_TABS[(i + step + CMD_TABS.length) % CMD_TABS.length][0]; draw(); tabs.querySelector('.on')?.focus(); };
  function draw() {
    clear(tabs, CMD_TABS.map(([k, label]) => h('button', {
      type: 'button', role: 'tab', class: k === at ? 'on' : '', 'aria-selected': String(k === at), tabindex: k === at ? '0' : '-1',
      onclick: () => { at = k; draw(); },
    }, label)));
    panel.setAttribute('aria-label', CMD_TABS.find(([k]) => k === at)[1]);
    clear(panel, [tabBody(at, sid)]);
  }
  const head = h('div', { class: 'cmd-sheet-head' }, tabs,
    h('button', { class: 'cmd-x', type: 'button', 'aria-label': 'Close (Esc)', title: 'Close (Esc)', onclick: () => s?.close() }, icon('x')));
  const body = h('div', { class: 'cmd-sheet-body' }, head, panel,
    h('p', { class: 'cmd-sheet-keys small muted' }, '←/→ switch · Esc close'));
  body.addEventListener('keydown', (ev) => {
    if (ev.target.closest('input, textarea, select')) return;
    if (ev.key === 'ArrowRight' || ev.key === 'ArrowLeft') { ev.preventDefault(); go(ev.key === 'ArrowRight' ? 1 : -1); }
  });
  draw();
  s = sheet({ label: 'Usage, context and commands', cls: 'cmd-sheet', wide: true, body });
  setTimeout(() => tabs.querySelector('.on')?.focus(), 0);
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
  // from its next action on while it runs, else from its next request (follow_up's `mode`); the
  // server checks both as for a new run.
  const mode = createSelect('This task’s permissions', MODES.map(([k, label, hint]) => [k, MODE_CHIP[k] || label, `${label}. ${hint || ''}`.trim()]), '', { cls: 'dock-mode quiet-pick dock-chip bordered' });
  let modeSession = null;
  const modeNow = () => currentSession()?.mode || state.info?.config?.mode || 'ask';
  const modes = liveMode(mode, {
    session: () => state.current, going: () => live(), current: modeNow, post,
    fail: (e) => { fail(e); refreshSessions(); },
    done: (id, m) => { modeChanged(id, m); toast(`${modeLabel(m)}, from cuse’s next action.`); },
  });
  // Send: a white button with an arrow. Enter sends, Shift+Enter is a new line.
  const send = h('button', { class: 'dock-send', type: 'button', 'aria-keyshortcuts': 'Enter', onclick: () => submit() },
    sendGlyph(), h('span', { class: 'sr-only' }, 'Continue'));
  const g = promptGlyph();
  const glyphEl = h('span', { class: 'dock-glyph pglyph', 'aria-hidden': 'true', hidden: !g }, g);
  // A "/" at the start lists the app's commands and the person's own (compose.js); files and
  // images are attached with the paperclip, by dropping or by pasting.
  const menu = slashMenu(ta, { local: COMMANDS, onLocal: () => submit(), workdir: () => currentSession()?.workdir || currentSession()?.folder || '' });
  const offer = offerChip();          // research-pane.md 6: "Continue from" what the person did in the pane
  const att = attachments({ workdir: () => currentSession()?.workdir || currentSession()?.folder || '', onError: (t) => toast(t, 'error') });
  const mic = microphone({ insert: (t) => insertAt(ta, t), onError: (t) => toast(t, 'error') });
  // Running tasks and processes, one chip each, just above the box (side-chats-forks-tasks.md, part 4).
  const strip = createStrip({
    sid: () => state.current,
    open: (id, x) => openBackgroundAt(x?.key),
    stopped: () => { const r = runOf(state.current); r.tasks = null; touch('tasks'); },
  });
  const side = h('button', { class: 'dock-side', type: 'button', 'aria-keyshortcuts': 'Control+/', title: 'Side chat: ask about this conversation without changing the task (Ctrl+/)', onclick: () => el.aside.toggle() },
    icon('note'), h('span', null, 'Side chat'));
  const root = h('div', { class: 'dock', role: 'region', 'aria-label': 'Write to this task' },
    strip.root,
    h('div', { class: 'dock-box composer' }, menu.root,
      att.chips,
      h('div', { class: 'dock-row' }, glyphEl, h('div', { class: 'dock-field' }, menu.field), att.button, att.input, mic.button, mode, effort, send)),
    h('div', { class: 'dock-under' }, offer.el, side));
  att.wire(root);
  const grow = () => { ta.style.height = 'auto'; ta.style.height = `${Math.min(ta.scrollHeight, 220)}px`; };
  const sync = () => { send.classList.toggle('live', !!ta.value.trim()); };
  ta.addEventListener('input', () => { grow(); sync(); });
  ta.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); armKey(ev, ta); submit(ev.ctrlKey || ev.metaKey); }
    else if (ev.key === 'Escape' && !ev.isComposing) { ev.preventDefault(); ta.blur(); }   // Esc leaves the field; the text stays
  });
  let busy = false;
  // Ctrl+Enter while a run goes, and commands later in a prompt: done when the run ends.
  const after = [];          // { sid, text } to send, or { sid, cmd } to open
  const live = () => { const s = currentSession(); return !!(s && isLive(runOf(s.id).status || s.status)); };

  async function submit(queue = false) {
    let text = ta.value.trim();
    if (!text || busy || !state.current) { ta.focus(); return; }
    if (queue && live()) {
      after.push({ sid: state.current, text: text + att.suffix(), seen: true });
      ta.value = ''; grow(); att.clear(); sync();
      toast(`Queued (${after.filter((a) => a.text).length}): sent when this run ends.`);
      return;
    }
    const [rest, cmds] = splitLater(text, (n) => COMMANDS.some(([c]) => c === `/${n}`));
    if (cmds.length) {
      if (!rest) { ta.value = ''; grow(); sync(); commandSheet(cmds[0]); return; }
      cmds.forEach((cmd) => after.push({ sid: state.current, cmd, seen: live() }));
      text = rest;
    }
    // A local command is answered in the view; it never reaches the agent or an approval.
    const cmd = text.toLowerCase();
    if (COMMANDS.some(([c]) => c === cmd)) { ta.value = ''; grow(); sync(); commandSheet(cmd); return; }
    if (att.busy()) { toast('Wait a moment: an attachment is still being saved.'); return; }
    const full = text + att.suffix();
    busy = true; send.disabled = true;
    const level = effort.value && !effort.disabled ? { effort: effort.value } : {};
    if (modes.chosen()) level.mode = modes.chosen();
    try {
      if (live()) {
        await post(`/api/sessions/${enc(state.current)}/message`, { text: full });
        // steering.md 2: the note waits for the plan step to end; "Send now" delivers it at once.
        const sid = state.current;
        const t = toast('Note sent. The agent reads it when this plan step ends.');
        t.insertBefore(h('button', { class: 'btn small', type: 'button', onclick: () => {
          post(`/api/sessions/${enc(sid)}/message`, { now: true }).then(() => { t.remove(); toast('Sent now.'); }, fail);
        } }, 'Send now'), t.lastChild);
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

  function flushAfter() {
    const s = currentSession();
    if (!s || busy || !after.length) return;
    if (live()) { after.forEach((a) => { if (a.sid === s.id) a.seen = true; }); return; }
    const i = after.findIndex((a) => a.sid === s.id && a.seen);   // only once its run was seen going
    if (i < 0) return;
    const [a] = after.splice(i, 1);
    if (a.cmd) { commandSheet(a.cmd); return; }
    post(`/api/sessions/${enc(a.sid)}/follow_up`, { text: a.text }).then(() => refreshSessions(), fail);
  }

  function update() {
    setTimeout(flushAfter, 0);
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
    if (state.current !== modeSession) { modeSession = state.current; modes.reset(); }
    modes.sync();
    // Not a sub-agent's own (it goes by its parent's), and not from a phone while the task runs.
    mode.disabled = l && (!!s?.parent || !!globalThis.CUSE_TRANSPORT);
    mode.title = l ? 'This task’s permissions. A change counts from cuse’s next action.'
                   : 'This task’s permissions, from its next request on. The default for new tasks is in Settings.';
    syncEffort(l);
    sync();
    strip.update();
  }
  // The chips age by the second; an ended one leaves after 5 s.
  setInterval(() => {
    if (root.hidden) return;
    if (live() || !strip.root.hidden) pollProcs(() => strip.update());    // processes are asked for at most every 2 s
    strip.update();
  }, 1000);

  return {
    root, update, input: ta,
    focus() { ta.focus(); },
    draft(text) { ta.value = text; grow(); sync(); ta.focus(); ta.setSelectionRange(text.length, text.length); },
  };
}

// A solid return arrow: the key the person would press.
const sendGlyph = () => icon('arrowUp', 'send-glyph');

/** A chip was clicked: Background comes forward, scrolled to that row. */
function openBackgroundAt(key) {
  el.panes.reveal('background', { focus: false });
  if (!key) return;
  const find = (n) => {
    const row = document.querySelector(`.bg-list [data-key="${CSS.escape(key)}"]`);
    if (!row) { if (n < 8) setTimeout(() => find(n + 1), 60); return; }
    row.scrollIntoView({ block: 'nearest', behavior: calm() ? 'auto' : 'smooth' });
    row.classList.add('hit');
    setTimeout(() => row.classList.remove('hit'), 1600);
  };
  requestAnimationFrame(() => find(0));
}

/** Ctrl+/: the side chat opens over the thread, or closes. */
export const toggleAside = () => { if (state.current && base() === 'run') el.aside?.toggle(); };

export const focusComposer =() => (state.current ? el.dock?.focus() : document.getElementById('composer')?.focus());
export { stopCurrent };
