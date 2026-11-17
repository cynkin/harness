// The app: boot, the event stream, panels, theme, keyboard. Views live in views/.
import { h, clear, iconButton, isLive, count, duration, toMs, liveSeconds } from './dom.js';
import { icon } from './icons.js';
import { state, set, on, touch, save, load, run as runOf, currentSession } from './store.js';
import { get, post, enc, hasToken, openStream } from './api.js';
import { applyChunk, stripUnsafe } from './term.js';
import { mountRun, stopCurrent, focusComposer, errorBox, answer } from './views/run.js';
import { mountSessions, focusSearch } from './views/sessions.js';
import { mountInspector } from './views/inspector.js';
import { mountSettings } from './views/settings.js';
import { mountHarness } from './views/harness.js';
import { openNewTask as newTaskSheet, openFirstRun, openPalette, sheetOpen, closeSheet } from './views/sheets.js';

const $ = (id) => document.getElementById(id);
let stream = null;

// --- things views call ---

export const openNewTask = (goal = '') => newTaskSheet(goal);

export function toast(text, kind = '') {
  const t = h('div', { class: `toast ${kind}`, role: kind === 'error' ? 'alert' : 'status' }, icon(kind === 'error' ? 'alert' : 'check'), h('span', null, text));
  $('toasts').append(t);
  setTimeout(() => t.remove(), kind === 'error' ? 7000 : 3500);
}

export async function refreshInfo() {
  const info = await get('/api/state');
  set({ info });
  return info;
}

let refreshing = null;
export function refreshSessions() {
  if (refreshing) return refreshing;
  refreshing = get(`/api/sessions${state.query ? `?q=${enc(state.query)}` : ''}`)
    .then((sessions) => {
      const at = Date.now();
      for (const s of sessions) s.paused = { seconds: s.paused_seconds || 0, at };
      set({ sessions, sessionsStatus: 'ready' });
    })
    .catch((e) => set({ sessionsStatus: 'error', sessionsError: e.message }))
    .finally(() => { refreshing = null; });
  return refreshing;
}

export async function startTask(body) {
  const { id } = await post('/api/sessions', body);
  set({ current: id, view: 'run', sessions: [{ id, goal: body.goal, status: 'running', started: Date.now() / 1000, steps: 0, cost: 0 }, ...state.sessions] });
  refreshSessions();
  return id;
}

export async function loadRun(id) {
  const r = runOf(id);
  if (r.load === 'loading') return;
  r.load = 'loading';
  const after = r.events.length ? r.events[r.events.length - 1].seq : -1;
  try {
    const res = await get(`/api/sessions/${enc(id)}/events?after=${after}`);
    addEvents(r, res.events || []);
    r.status = res.status; r.pending = res.pending || []; r.load = 'ready';
  } catch (e) {
    r.load = 'error'; r.error = e.message;
  }
  if (id === state.current) { touch('current'); }
}

function addEvents(r, events) {
  let added = 0;
  for (const e of events) {
    if (r.seqs.has(e.seq)) continue;
    r.seqs.add(e.seq);
    if (r.events.length && e.seq < r.events[r.events.length - 1].seq) { r.events.push(e); r.events.sort((a, b) => a.seq - b.seq); }
    else r.events.push(e);
    added++;
  }
  return added;
}

export function openSettings(section) {
  closeSheet();
  set({ view: 'settings', ...(typeof section === 'string' ? { section } : {}) });
}
export const closeSettings = () => set({ view: 'run' });
// A click handler passes its event: only a string names a tab.
export const openHarness = (tab) => set({ view: 'harness', harnessTab: typeof tab === 'string' ? tab : 'overview' });
// Open trace: the Traces view on one session, and one event of it when seq is given.
export const openTrace = (session, seq = null) => set({ view: 'harness', harnessTab: 'traces', trace: { session, seq } });

export function setReduceMotion(on) {
  set({ reduceMotion: !!on });
  save('cuse.reduce-motion', !!on);
}

export function togglePanel(side) {
  set({ panels: { ...state.panels, [side]: !state.panels[side] } });
  save('cuse.panels', state.panels);
}

export function setSessionFilter(sessionFilter) { set({ sessionFilter }); }

export function togglePinnedSession(id) {
  const pinned = new Set(state.pinnedSessions || []);
  pinned.has(id) ? pinned.delete(id) : pinned.add(id);
  const next = [...pinned];
  save('cuse.pinned-sessions', next);
  set({ pinnedSessions: next });
}

export function setTheme(theme) {
  set({ theme });
  save('cuse.theme', theme);
}

// --- the stream ---

function onMessage(m) {
  if (!m || !m.session) return;
  const r = state.runs.get(m.session);
  if (m.type === 'event') {
    if (r && r.load === 'ready') {
      const last = r.events.length ? r.events[r.events.length - 1].seq : -1;
      if (m.event.seq > last + 1) { r.load = 'idle'; loadRun(m.session).then(() => touch('events')); return; }
      if (addEvents(r, [m.event])) {
        if (m.event.type === 'change') r.changes = null, touch('changes');
        if (m.event.type === 'tool' && m.event.changed) r.artifacts = null, touch('changes');
        if (m.session === state.current) touch('events');
      }
    }
    if (m.event.type === 'end') refreshSessions();
    if (r && r.stream && ['assistant', 'end'].includes(m.event.type)) { r.stream = null; touch('delta'); }
  } else if (m.type === 'delta') {
    // The reply as it streams (O1); the logged assistant event replaces it.
    if (r) {
      const s = r.stream || (r.stream = { text: '', reasoning: '', tool: '' });
      if (m.kind === 'tool') s.tool = m.text;
      else if (m.kind === 'reasoning') s.reasoning = (s.reasoning + m.text).slice(-2000);
      else s.text = (s.text + m.text).slice(-4000);
      if (m.session === state.current) touch('delta');
    }
  } else if (m.type === 'shell') {
    // A command's output as it runs. Display only: the logged tool event holds the result.
    if (r) {
      let s = r.shells.get(m.call);
      if (!s) {
        s = { command: '', background: false, lines: [''], started: Date.now(), done: false, code: null, seconds: null, stopped: false };
        r.shells.set(m.call, s);
      }
      if (m.command) s.command = m.command;
      if (m.background != null) s.background = !!m.background;
      if (m.text) applyChunk(s.lines, stripUnsafe(m.text));
      if (m.done) { s.done = true; s.code = m.code ?? null; s.seconds = m.seconds ?? null; s.stopped = !!m.stopped; }
      if (m.session === state.current) touch('shell');
    }
  } else if (m.type === 'status') {
    if (r) r.status = m.status;
    const s = state.sessions.find((x) => x.id === m.session);
    if (s) {
      s.status = m.status;
      if (m.paused_seconds != null) s.paused = { seconds: m.paused_seconds, at: Date.now() };
    } else refreshSessions();
    touch('sessions', 'runstatus');
    if (!isLive(m.status)) {
      refreshSessions();
      if (r && r.stream) { r.stream = null; touch('delta'); }    // a run stopped mid-reply leaves no half row
      if (r) {                                                   // a foreground command cannot outlive its run
        for (const sh of r.shells.values()) if (!sh.done && !sh.background) { sh.done = true; sh.stopped = true; }
        if (m.session === state.current) touch('shell');
      }
    }
  } else if (m.type === 'request') {
    if (r && !r.pending.some((p) => p.id === m.request.id)) { r.pending.push(m.request); touch('pending'); }
    const s = state.sessions.find((x) => x.id === m.session);
    if (s) { s.status = 'waiting'; touch('sessions'); }
    if (m.session !== state.current) toast(m.request.kind === 'question' ? 'A run has a question for you.' : 'A run is waiting for your permission.');
  } else if (m.type === 'settled') {
    if (r) { r.pending = r.pending.filter((p) => p.id !== m.id); touch('pending'); }
  }
}

function onStreamState(s, recovered) {
  set({ connection: s });
  if (s === 'open' && recovered) {
    // Catch up on what was missed while the stream was down.
    refreshSessions();
    if (state.current) { runOf(state.current).load = 'idle'; loadRun(state.current).then(() => touch('events', 'pending')); }
  }
}

// --- layout ---

function renderChrome() {
  const app = $('app');
  app.classList.toggle('left-open', !!state.panels.left);
  app.classList.toggle('right-open', !!state.panels.right);
  $('toggle-left').setAttribute('aria-pressed', String(!!state.panels.left));
  $('toggle-right').setAttribute('aria-pressed', String(!!state.panels.right));
  $('left').hidden = !state.panels.left;
  // Under 760 px the runs panel floats over the run, so the strip stays beside it.
  $('strip').hidden = !!state.panels.left && window.innerWidth >= 760;
  $('right').hidden = !state.panels.right;
  const s = currentSession();
  // The run shows its own name as the page title; the top bar repeats it only for other views.
  $('title').textContent = state.view === 'settings' ? 'Settings' : state.view === 'harness' ? 'Harness' : s || state.current ? '' : 'New task';
  document.title = state.view === 'settings' ? 'Settings · cuse' : state.view === 'harness' ? 'Harness · cuse' : s ? `${s.goal.slice(0, 60)} · cuse` : 'cuse';
  $('run-view').hidden = state.view !== 'run';
}

function renderConnection() {
  const b = $('conn');
  if (state.connection === 'lost') {
    clear(b, h('div', { class: 'banner', role: 'status' }, icon('alert'),
      h('span', null, 'Lost the connection to the app\'s server. Reconnecting…'),
      h('button', { class: 'btn quiet small', type: 'button', onclick: () => stream?.retryNow() }, 'Reconnect now')));
  } else clear(b);
}

function renderTelemetry() {
  const bar = $('telemetry');
  if (!bar) return;
  const session = currentSession();
  const run = session ? state.runs.get(session.id) : null;
  const events = run?.events || [];
  // The end event carries the run's total; before it, add up the model replies (not both).
  const end = events.findLast?.((event) => event.type === 'end' && event.usage);
  const used = (u) => (u?.prompt || 0) + (u?.completion || 0);
  const tokens = end ? used(end.usage) : events.reduce((total, event) => total + (event.type === 'assistant' ? used(event.usage) : 0), 0);
  const tokenLimit = state.info?.config?.limits?.tokens || 0;
  const liveRuns = state.sessions.filter((item) => isLive(item.status)).length;
  const seconds = session && isLive(run?.status || session.status) && session.started ? liveSeconds(session.started, run?.status || session.status, session.paused) : session?.seconds;
  const connection = state.connection === 'open' ? ['online', 'Connected'] : state.connection === 'lost' ? ['lost', 'Reconnecting'] : ['connecting', 'Connecting'];
  const runLabel = liveRuns ? `${liveRuns} active run${liveRuns === 1 ? '' : 's'}` : 'No active runs';
  const context = tokens ? `${count(tokens)}${tokenLimit ? ` / ${count(tokenLimit)}` : ''} tokens` : 'No tokens used yet';
  clear(bar,
    h('span', { class: `telemetry-item ${connection[0]}` }, h('i', { 'aria-hidden': 'true' }), connection[1]),
    h('span', { class: 'telemetry-item' }, icon('play'), h('b', null, runLabel)),
    h('span', { class: 'telemetry-item' }, icon('clock'), 'This run', h('b', null, session ? duration(seconds) || '—' : '—')),
    h('span', { class: `telemetry-item usage${session?.status === 'out_of_budget' ? ' limit' : ''}` }, icon('gauge'), h('b', null, session?.status === 'out_of_budget' ? 'Usage limit reached' : context)));
}

function applyTheme() {
  const t = state.theme;
  if (THEMES.includes(t)) document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
  document.documentElement.classList.toggle('reduce-motion', !!state.reduceMotion);
}
export const THEMES = ['light', 'dark', 'rose-light', 'rose-dark', 'pink-dark', 'green-dark', 'green-light', 'violet-dark', 'amber-dark', 'ocean-light'];

// The frameless development window (window.py) exposes minimize, toggle_maximize and close.
// Anywhere else (a browser, the Tauri shell with its own frame) the controls stay hidden.
window.cuseWindow = (action) => window.pywebview?.api?.[action]?.();
function showWindowControls() {
  const ok = typeof window.pywebview?.api?.minimize === 'function';
  $('app').classList.toggle('has-window-controls', ok);
  document.querySelector('.window-controls').hidden = !ok;
}
window.addEventListener('pywebviewready', showWindowControls);

// The runs panel's width: dragged, or arrow keys on the handle; remembered; double-click resets.
const LEFT_W = [220, 280, 440];   // min, default, max
function mountResizer() {
  const app = $('app'), grip = $('left-resize');
  if (!grip) return;
  const apply = (w) => { w = Math.round(Math.min(LEFT_W[2], Math.max(LEFT_W[0], w))); app.style.setProperty('--left-w', `${w}px`); grip.setAttribute('aria-valuenow', String(w)); return w; };
  let width = apply(+load('cuse.leftW', LEFT_W[1]) || LEFT_W[1]);
  grip.setAttribute('aria-valuemin', String(LEFT_W[0])); grip.setAttribute('aria-valuemax', String(LEFT_W[2]));
  const keep = () => save('cuse.leftW', width);
  grip.addEventListener('pointerdown', (ev) => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    grip.setPointerCapture(ev.pointerId);
    const x0 = ev.clientX, w0 = width;
    grip.classList.add('dragging'); app.classList.add('resizing');
    const move = (m) => { width = apply(w0 + m.clientX - x0); };
    const up = () => { grip.removeEventListener('pointermove', move); grip.classList.remove('dragging'); app.classList.remove('resizing'); keep(); };
    grip.addEventListener('pointermove', move);
    grip.addEventListener('pointerup', up, { once: true });
    grip.addEventListener('pointercancel', up, { once: true });
  });
  grip.addEventListener('dblclick', () => { width = apply(LEFT_W[1]); keep(); });
  grip.addEventListener('keydown', (ev) => {
    const step = ev.shiftKey ? 48 : 16;
    if (ev.key === 'ArrowLeft') width = apply(width - step);
    else if (ev.key === 'ArrowRight') width = apply(width + step);
    else if (ev.key === 'Home') width = apply(LEFT_W[0]);
    else if (ev.key === 'End') width = apply(LEFT_W[2]);
    else return;
    ev.preventDefault(); keep();
  });
}

// --- keyboard ---

function typing() {
  const a = document.activeElement;
  return !!a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable || !!a.closest?.('.xterm'));
}

function onKey(ev) {
  const ctrl = ev.ctrlKey || ev.metaKey;
  const k = ev.key.toLowerCase();
  if (ctrl && k === 'k') { ev.preventDefault(); if (sheetOpen()) closeSheet(); else openPalette(); return; }
  if (sheetOpen()) return;
  if (ctrl && ev.shiftKey && k === 'h') { ev.preventDefault(); openHarness(); return; }
  if (ctrl && k === 'n') { ev.preventDefault(); openNewTask(); }
  else if (ctrl && k === 'f') { ev.preventDefault(); if (!state.panels.left) togglePanel('left'); requestAnimationFrame(focusSearch); }
  else if (ctrl && k === 'b') { ev.preventDefault(); togglePanel('left'); }
  else if (ctrl && k === 'i') { ev.preventDefault(); togglePanel('right'); }
  else if (ctrl && k === '.') { ev.preventDefault(); stopCurrent(); }
  else if (ctrl && k === ',') { ev.preventDefault(); openSettings(); }
  else if (k === 'escape') {
    if (state.view === 'settings' || state.view === 'harness') { ev.preventDefault(); closeSettings(); }
    else if (window.innerWidth < 1100 && state.panels.right) togglePanel('right');
  } else if (!ctrl && !ev.altKey && !ev.repeat && /^[1-4]$/.test(ev.key) && !typing()) {
    // A digit answers the approval on screen, but never a held key, never while typing, and
    // never in the first moment after the card appears (a keystroke meant for something else).
    const r = state.current && state.runs.get(state.current);
    const q = r?.pending.find((p) => p.kind === 'approval');
    const card = q && document.querySelector(`.card.ask[data-rid="${CSS.escape(q.id)}"]`);
    const age = card ? performance.now() - (+card.dataset.shown || 0) : 0;
    if (q && state.view === 'run' && card && age > 800) { ev.preventDefault(); card.querySelectorAll('.card-actions button')[+ev.key - 1]?.click(); }
  }
}

// --- boot ---

async function boot() {
  $('topbar-left-actions').append(iconButton('panelLeft', 'Show or hide runs (Ctrl+B)', () => togglePanel('left'), { id: 'toggle-left', 'aria-pressed': 'true' }));
  $('topbar-actions').append(
    iconButton('command', 'Open command palette (Ctrl+K)', () => openPalette()),
    iconButton('gauge', 'Open Harness workspace (Ctrl+Shift+H)', () => openHarness(), { id: 'open-harness', 'aria-keyshortcuts': 'Control+Shift+H' }),
    iconButton('panelRight', 'Show or hide the inspector (Ctrl+I)', () => togglePanel('right'), { id: 'toggle-right', 'aria-pressed': 'false' }),
  );
  mountResizer();
  mountRun($('run-view'));
  mountSessions($('left'), $('strip'));
  mountInspector($('right'));
  mountSettings($('main'));
  mountHarness($('main'));
  on(['panels', 'current', 'view', 'sessions'], renderChrome);
  on(['connection'], renderConnection);
  on(['connection', 'sessions', 'current', 'events', 'runstatus', 'info'], renderTelemetry);
  on(['theme', 'reduceMotion'], applyTheme);
  applyTheme();
  renderChrome();
  renderTelemetry();
  showWindowControls();
  document.addEventListener('keydown', onKey);
  matchMedia('(max-width: 1099px)').addEventListener('change', renderChrome);
  matchMedia('(max-width: 759px)').addEventListener('change', renderChrome);

  if (!hasToken()) return fatal('This window was opened without its access token. Close it and start the app again.');
  try { await refreshInfo(); }
  catch (e) { return fatal(`The app could not start. ${e.message}`); }
  set({ boot: 'ready' });
  await refreshSessions();
  stream = openStream(onMessage, onStreamState);
  const firstRun = state.info.first_run ?? !state.info.providers.some((p) => p.has_key);
  if (firstRun) openFirstRun();
  // Open the run that is waiting on the person, else the latest.
  const pick = state.sessions.find((s) => s.status === 'waiting') || state.sessions.find((s) => s.status === 'running');
  if (pick) set({ current: pick.id });
  else touch('current');
  setInterval(() => { if (state.sessions.some((s) => isLive(s.status))) refreshSessions(); }, 15000);
  setInterval(renderTelemetry, 1000);
}

function fatal(text) {
  set({ boot: 'error', bootError: text });
  clear($('run-view'), h('div', { class: 'column fatal' }, errorBox(text, () => location.reload())));
}

// Under 1100 px the inspector floats over the run: a click on the dimmed run closes it.
document.addEventListener('click', (ev) => {
  if (window.innerWidth < 1100 && state.panels.right && ev.target.classList?.contains('frame')) togglePanel('right');
  // Under 760 px the runs panel floats too: a click outside it, or picking a run, closes it.
  else if (window.innerWidth < 760 && state.panels.left && (ev.target.classList?.contains('frame') || ev.target.closest?.('.srow'))) togglePanel('left');
});

boot();
