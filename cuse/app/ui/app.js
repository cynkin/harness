// The app: boot, the event stream, panels, theme, keyboard. Views live in views/ (internal notes).
import { h, clear, isLive } from './dom.js';
import { icon } from './icons.js';
import { state, set, on, touch, save, load, run as runOf, currentSession, memo, base, promptGlyph } from './store.js';
import { get, post, enc, hasToken, openStream } from './api.js';
import { applyChunk, stripUnsafe } from './term.js';
import { mountTask, showHome, focusComposer, toggleModule, toggleAside } from './views/task.js';
import { toggleStage, leaveStage, screenStaged, browserKey } from './views/screen.js';
import { stopCurrent, errorBox } from './views/run.js';
import { mountNav, loadWorkspaces } from './views/nav.js';
import { watchUpdates, checkUpdate } from './ui/update.js';
import { linkShell } from './ui/shell.js';
import { openPalette } from './views/palette.js';
import { mountSettings } from './views/settings.js';
import { mountHarness } from './views/harness.js';
import { mountScheduled } from './views/scheduled.js';
import { openFirstRun, sheetOpen, closeSheet } from './views/sheets.js';
import { drawerOpen, closeDrawer } from './ui/drawer.js';
import { mountTooltips } from './ui/tooltip.js';
import { openShortcuts } from './ui/shortcuts.js';
import { armKey, keyCounts } from './ui/gesture.js';
import { keyTarget } from './ui/answerkeys.js';
import { keyTrouble } from './ui/left.js';
import { wireTextKeys } from './ui/textkeys.js';
import { controlMessage, forgetStopped } from './ui/control.js';
import { switchLook, openBeside, takeCarried } from './look.js';

const $ = (id) => document.getElementById(id);
let stream = null;

// --- things views call ---

/** The New task screen; a goal (Run again, Duplicate) fills its field. */
export function openNewTask(goal = '') { closeSheet(); showHome(typeof goal === 'string' ? goal : ''); }

/** Open a task on the tab it was left on (or `tab`). focus: move focus to its title, for keyboard jumps. */
export function openTask(id, { tab = null, focus = false } = {}) {
  if (!id) return;
  set({ current: id, view: 'run', tab: tab || memo.get(id)?.tab || 'overview' });
  if (focus) landFocus();
}

/** After a jump, focus goes to the heading of what is now on screen, never to a button. */
export function landFocus() {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    const t = state.view === 'settings' ? document.querySelector('.settings .set-link.on')
      : state.view === 'harness' ? document.querySelector('.harness:not([hidden]) h1')
      : state.view === 'scheduled' ? document.querySelector('.sched:not([hidden]) h1')
      : state.current ? document.querySelector('.ftitle-btn') : document.querySelector('#composer');
    if (!t) return;
    if (!t.matches('textarea,button,input') && !t.hasAttribute('tabindex')) t.setAttribute('tabindex', '-1');
    t.focus({ preventScroll: true });
  }));
}

/** The tasks waiting on the person, in task-list order. */
export const needsYou = () => state.sessions.filter((s) => s.status === 'waiting');

/** Ctrl+J: the next task that waits on the person, after the one shown; wraps. Never answers anything. */
export function nextNeedsYou() {
  const need = needsYou();
  if (!need.length) { toast('No task is waiting for you.'); return; }
  const i = need.findIndex((s) => s.id === state.current);
  const next = need[(i + 1) % need.length];
  if (next.id === state.current && state.view === 'run') { landFocus(); return; }
  openTask(next.id, { focus: true });
}

// --- view history: Alt+Left / Alt+Right and the mouse's back and forward buttons ---

const hist = { list: [], at: -1, moving: false };
const here = () => ({ view: state.view, current: state.current, tab: state.tab, section: state.section, harnessTab: state.harnessTab });
const same = (a, b) => !!a && !!b && a.view === b.view && a.current === b.current
  && (a.view !== 'run' || a.tab === b.tab) && (a.view !== 'settings' || a.section === b.section) && (a.view !== 'harness' || a.harnessTab === b.harnessTab);
function recordPlace() {
  if (hist.moving || state.boot !== 'ready' || state.view === 'settings') return;   // Settings is an overlay, not a place
  const p = here();
  if (same(p, hist.list[hist.at])) { hist.list[hist.at] = p; return; }
  hist.list = hist.list.slice(0, hist.at + 1);
  hist.list.push(p);
  if (hist.list.length > 60) hist.list.shift();
  hist.at = hist.list.length - 1;
  touch('history');
}
/** Whether Back (-1) or Forward (+1) has somewhere to go: the title bar's arrows follow it. */
export const canGo = (step) => hist.at + step >= 0 && hist.at + step < hist.list.length;
export function goHistory(step) {
  let i = hist.at + step;
  // Skip places whose task was removed.
  while (i >= 0 && i < hist.list.length && hist.list[i].current && !state.sessions.some((s) => s.id === hist.list[i].current)) i += step;
  if (i < 0 || i >= hist.list.length) return false;
  hist.at = i;
  hist.moving = true;
  closeSheet(); closeDrawer();
  set({ ...hist.list[i] });
  touch('history');
  // The store notifies on a microtask; history stops ignoring changes after that pass.
  queueMicrotask(() => queueMicrotask(() => { hist.moving = false; }));
  landFocus();
  return true;
}

/** One of the task's views: overview | activity | technical | files. */
export const openTab = (tab) => set({ view: 'run', tab });

/** kind: '' (done), 'error' or 'warn' (the person may want to act). action: { label, run(ev) }, a button in it.
 *  stays: until it is dismissed or taken away by what made it. `seconds`: how long another one shows. */
export function toast(text, kind = '', { action = null, stays = false, seconds = 0 } = {}) {
  const key = kind === 'error' && keyTrouble(text) && !(state.view === 'settings' && state.section === 'models');
  const t = h('div', { class: `toast ${kind}${stays ? ' stays' : ''}`, role: kind === 'error' || stays ? 'alert' : 'status' }, icon(kind ? 'alert' : 'check'), h('span', { class: 'toast-text' }, text,
    action ? h('button', { class: 'btn small toast-act', type: 'button', onclick: action.run }, action.label) : null),
    key ? h('button', { class: 'btn link', type: 'button', onclick: () => { t.remove(); openSettings('models'); } }, 'Models and keys') : null,
    h('button', { class: 'toast-x', type: 'button', 'aria-label': 'Dismiss', onclick: () => t.remove() }, icon('x')));
  $('toasts').append(t);
  if (stays) return t;
  // Time runs only while the pointer is away, so a message being read stays.
  let left = seconds * 1000 || (kind === 'error' ? 7000 : 3500), timer = 0, since = 0;
  const go = () => { since = Date.now(); timer = setTimeout(() => t.remove(), left); };
  t.addEventListener('pointerenter', () => { clearTimeout(timer); left -= Date.now() - since; });
  t.addEventListener('pointerleave', go);
  go();
  return t;
}

export async function refreshInfo() {
  const info = await get('/api/state');
  set({ info });
  return info;
}

let refreshing = null, askedAgain = false;
export function refreshSessions() {
  // Asked while a read is under way: what that one brings may be older than what was just heard (a
  // run's last status), so it is dropped and the list is read once more.
  if (refreshing) { askedAgain = true; return refreshing; }
  const read = () => get(`/api/sessions${state.query ? `?q=${enc(state.query)}` : ''}`)
    .then((sessions) => {
      if (askedAgain) { askedAgain = false; return read(); }
      const at = Date.now();
      for (const s of sessions) s.paused = { seconds: s.paused_seconds || 0, at };
      set({ sessions, sessionsStatus: 'ready' });
    });
  refreshing = read()
    .catch((e) => set({ sessionsStatus: 'error', sessionsError: e.message }))
    .finally(() => { refreshing = null; askedAgain = false; });
  return refreshing;
}

/** A task's permission mode changed: shown at once, before the list is read again. */
export function modeChanged(id, mode) {
  const s = state.sessions.find((x) => x.id === id);
  if (s) s.mode = mode;
  refreshSessions();
}

export async function startTask(body) {
  const { id } = await post('/api/sessions', body);
  set({ current: id, view: 'run', tab: 'overview', sessions: [{ id, goal: body.goal, status: 'running', started: Date.now() / 1000, steps: 0, cost: 0 }, ...state.sessions] });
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

/** Settings opens over the place you are in; closing it leaves you there. */
export function openSettings(section) {
  closeSheet(); closeDrawer();
  set({ under: state.view === 'settings' ? state.under : state.view, view: 'settings', ...(typeof section === 'string' ? { section } : {}) });
}
export const closeSettings = () => { if (state.view === 'settings') set({ view: state.under || 'run' }); };
/** The Tasks place: the task you were on (or New task), with the list. */
export function openTasks() {
  set({ view: 'run', panels: { ...state.panels, left: true } });
}
/** Close the open sheet, then go somewhere (a link inside a sheet). */
export function closeSheetAnd(fn) { closeSheet(); fn(); landFocus(); }
// A click handler passes its event: only a string names a tab.
export const openHarness = (tab) => set({ view: 'harness', harnessTab: typeof tab === 'string' ? tab : 'overview' });
// Open trace: the Traces view on one session, and one event of it when seq is given.
export const openTrace = (session, seq = null) => set({ view: 'harness', harnessTab: 'traces', trace: { session, seq } });

export function setReduceMotion(on) {
  set({ reduceMotion: !!on });
  save('cuse.reduce-motion', !!on);
}

/** The prompt glyph (Settings > Appearance): '/', '❯', '>', '$' or 'none'. Every glyph on screen follows. */
export function setGlyph(g) {
  set({ glyph: g });
  save('cuse.glyph', g);
}
export function applyGlyph() {
  const g = promptGlyph();
  for (const el of document.querySelectorAll('.pglyph')) { el.textContent = g; el.hidden = !g; }
}

export function togglePanel(side) {
  // The inspector became the Technical tab (app-v3): "right" opens or leaves it.
  if (side === 'right') { set({ view: 'run', tab: state.tab === 'technical' && state.view === 'run' ? 'overview' : 'technical' }); return; }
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

/** The frame style (docs/designs/app-site-design.md, section 4): 'steps' or 'frames'. */
export function setFrame(frame) {
  const f = frame === 'steps' ? 'steps' : 'frames';
  set({ frame: f });
  save('cuse.frame', f);
  document.documentElement.dataset.frame = f;
}

/** The layout (docs/designs/app-site-design.md, section 4b): 'sidebar' or 'rail'. */
export function setLayout(layout) {
  const l = layout === 'rail' ? 'rail' : 'sidebar';
  set({ layout: l });
  save('cuse.layout', l);
  document.documentElement.dataset.layout = l;
}

export function setTheme(theme) {
  set({ theme });
  save('cuse.theme', theme);
}

// --- the stream ---

function onMessage(m) {
  if (m && controlMessage(m)) return;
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
    if (m.event.type === 'mode') modeChanged(m.session, m.event.mode);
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
  } else if (m.type === 'research') {
    // A crawl's progress or the person's research in the pane (research-pane.md): display only.
    if (m.session === state.current) touch('research');
  } else if (m.type === 'task') {
    // A background task's latest row (W21): the board and the strip's count follow it.
    if (r && m.task) {
      const list = r.tasks || [];
      const i = list.findIndex((t) => t.id === m.task.id);
      if (i >= 0) list[i] = m.task; else list.push(m.task);
      r.tasks = list;
      if (m.session === state.current) touch('tasks');
    }
  } else if (m.type === 'status') {
    if (r) r.status = m.status;
    const s = state.sessions.find((x) => x.id === m.session);
    if (s) {
      s.status = m.status; s.cut_off = !!m.cut_off;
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
  if (s === 'open' && recovered) forgetStopped();     // what still holds is told again
  if (s === 'open' && recovered) {
    // Catch up on what was missed while the stream was down.
    refreshSessions();
    if (state.current) { runOf(state.current).load = 'idle'; loadRun(state.current).then(() => touch('events', 'pending')); }
  }
}

// --- layout ---

function renderChrome() {
  const app = $('app');
  // The sidebar is in every place (app-v4.md, section 2): it is the way back from Harness too.
  const place = base();
  const left = !!state.panels.left;
  app.classList.toggle('left-open', left);
  app.dataset.view = place;
  $('left').hidden = !left;
  const s = currentSession();
  document.title = state.view === 'settings' ? 'Settings · cuse' : place === 'harness' ? 'Statistics · cuse' : place === 'scheduled' ? 'Scheduled · cuse' : s ? `${s.goal.slice(0, 60)} · cuse` : 'New task · cuse';
  $('run-view').hidden = place !== 'run';
}

function renderConnection() {
  const b = $('conn');
  // Nothing shows while connected; losing the server is said loudly, across the window.
  if (state.connection === 'lost') {
    clear(b, h('div', { class: 'banner lost', role: 'alert' }, icon('alert'),
      h('span', null, h('strong', null, 'Not connected to the app\'s server.'), ' Tasks cannot be started, answered or followed until it is back. Retrying…'),
      h('button', { class: 'btn small', type: 'button', onclick: () => stream?.retryNow() }, 'Retry now')));
  } else clear(b);
}

function applyTheme() {
  const t = state.theme;
  const d = document.documentElement.dataset;
  const k = themeKind(t);
  if (k !== t) { setTheme(k); return; }   // a removed theme name saved earlier: store its fallback
  if (k === 'light' || k === 'dark') d.theme = k;
  else delete d.theme;                    // 'system': the media query decides
  delete d.signals;
  document.documentElement.classList.toggle('reduce-motion', !!state.reduceMotion);
}
export const THEMES = ['light', 'dark'];
/** The theme a saved name stands for: dark themes go to dark, light themes to light, the rest to system. */
export function themeKind(t) {
  if (t === 'light' || t === 'dark' || t === 'system') return t;
  if (typeof t === 'string' && (t === 'black' || t === 'black2' || /-dark$/.test(t))) return 'dark';
  if (typeof t === 'string' && /-light$/.test(t)) return 'light';
  return 'system';
}

// The window's own title bar (internal notes, "Arrangement and polish").
// Desktop chrome is on when the shell can act on the window: pywebview's js_api (minimize,
// toggle_maximize, close), Tauri's global window API, or ?chrome=1 from a frameless shell.
// ?chrome=preview draws the same chrome in a browser, as a window on a desk, to check it.
const CHROME = new URLSearchParams(location.search).get('chrome') || '';
function tauriWindow() { try { return window.__TAURI__?.window?.getCurrentWindow?.() || null; } catch { return null; } }
window.cuseWindow = (action) => {
  if (CHROME === 'preview') {
    if (action === 'toggle_maximize') { const m = !document.documentElement.classList.contains('win-max'); document.documentElement.classList.toggle('win-max', m); syncMax(m); }
    else toast(action === 'close' ? 'Preview: the desktop window would close.' : 'Preview: the desktop window would minimize.');
    return;
  }
  const t = tauriWindow();
  if (t) { ({ minimize: () => t.minimize(), toggle_maximize: () => t.toggleMaximize(), close: () => t.close() })[action]?.(); return; }
  window.pywebview?.api?.[action]?.();
};
function syncMax(max) {
  const b = document.querySelector('.window-control.maximize');
  if (!b) return;
  b.classList.toggle('is-max', !!max);
  b.setAttribute('aria-label', max ? 'Restore' : 'Maximize');
  b.dataset.tip = max ? 'Restore down' : 'Maximize';
}
function showWindowControls() {
  const ok = CHROME === 'preview' || CHROME === '1' || !!tauriWindow() || typeof window.pywebview?.api?.minimize === 'function';
  document.documentElement.classList.toggle('desktop-chrome', ok);
  document.documentElement.classList.toggle('chrome-preview', CHROME === 'preview');
  document.querySelector('.window-controls').hidden = !ok;
  syncMax(false);
  const t = tauriWindow();
  if (t?.isMaximized) { const upd = () => t.isMaximized().then((m) => { document.documentElement.classList.toggle('win-max', m); syncMax(m); }).catch(() => {}); upd(); t.onResized?.(upd); }
}
window.addEventListener('pywebviewready', () => {
  showWindowControls();
  const api = window.pywebview?.api;
  if (typeof api?.is_maximized === 'function') {
    const upd = () => api.is_maximized().then((m) => { document.documentElement.classList.toggle('win-max', !!m); syncMax(m); }).catch(() => {});
    upd(); window.addEventListener('resize', upd);
  }
});
// pywebview: a press on the bar hands the move to Windows (snap included). Tauri uses
// data-tauri-drag-region itself; a double-click still reaches the dblclick handler below.
document.addEventListener('mousedown', (ev) => {
  const api = window.pywebview?.api;
  if (ev.button !== 0 || ev.detail > 1 || typeof api?.start_drag !== 'function') return;
  if (!document.documentElement.classList.contains('desktop-chrome')) return;
  if (ev.target.closest?.('.fbar, .sb-top') && !ev.target.closest('button, a, input, [role="button"], [role="link"]')) api.start_drag();
});
// Double-click on the bar maximizes or restores, as a Windows title bar does.
document.addEventListener('dblclick', (ev) => {
  if (!document.documentElement.classList.contains('desktop-chrome')) return;
  if (ev.target.closest?.('.fbar, .sb-top') && !ev.target.closest('button, a, input')) window.cuseWindow('toggle_maximize');
});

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

// --- zoom: the whole app, 80 to 150 per cent, remembered ---

const ZOOMS = [0.8, 0.9, 1, 1.1, 1.25, 1.4, 1.5];
let zoom = load('cuse.zoom', 1);
function applyZoom() {
  if (!ZOOMS.includes(zoom)) zoom = 1;
  document.documentElement.style.zoom = zoom === 1 ? '' : String(zoom);
  document.documentElement.style.setProperty('--zoom', String(zoom));
}
let zoomToast = null;
export function zoomBy(step) {
  const i = ZOOMS.indexOf(zoom);
  zoom = step === 0 ? 1 : ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, i + step))];
  applyZoom();
  save('cuse.zoom', zoom);
  zoomToast?.remove();
  zoomToast = toast(`Zoom ${Math.round(zoom * 100)}%${zoom === 1 ? '' : ' (Ctrl+0 resets)'}`);
}
applyZoom();
addEventListener('wheel', (ev) => {
  if (!ev.ctrlKey || sheetOpen()) return;
  ev.preventDefault();
  if (Math.abs(ev.deltaY) > 2) zoomBy(ev.deltaY < 0 ? 1 : -1);
}, { passive: false });

// --- keyboard ---

function typing() {
  const a = document.activeElement;
  if (a?.matches?.('.card.question input[type="checkbox"]')) return false;   // a choice just ticked: the digits still count
  return !!a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable || !!a.closest?.('.xterm')
    || !!a.closest?.('[data-sel],.sel-pop,.menu-pop,.drawer'));   // the custom select, an open menu or a drawer count as busy
}

function onKey(ev) {
  const ctrl = ev.ctrlKey || ev.metaKey;
  const k = ev.key.toLowerCase();
  // The person's key for the run's browser takes it over (internal notes) and hands it back (app-v4.md 6a), wherever the
  // focus is; first, so that it works whatever else the app does with that key.
  if (browserKey(ev, { mayTake: state.view === 'run' && !sheetOpen() && !drawerOpen() })) { ev.preventDefault(); return; }
  if (ctrl && !ev.altKey && (ev.key === '=' || ev.key === '+' || ev.key === '-' || ev.key === '_' || ev.key === '0')) {
    ev.preventDefault(); zoomBy(ev.key === '0' ? 0 : ev.key === '-' || ev.key === '_' ? -1 : 1); return;
  }
  if (ctrl && ev.shiftKey && !ev.altKey && k === 'l') { ev.preventDefault(); changeLook(); return; }
  if (ctrl && k === 'k') { ev.preventDefault(); closeDrawer(); if (sheetOpen()) closeSheet(); else openPalette(); return; }
  if (sheetOpen() || drawerOpen()) return;
  // Navigation keys: none of them answers an approval.
  if (ev.altKey && !ctrl && (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight') && !typing()) { ev.preventDefault(); goHistory(ev.key === 'ArrowLeft' ? -1 : 1); return; }
  if (ctrl && !ev.shiftKey && !ev.altKey && k === 'j') { ev.preventDefault(); nextNeedsYou(); return; }
  if (ev.key === '?' && !ctrl && !ev.altKey && !typing()) { ev.preventDefault(); openShortcuts(); return; }
  if (ctrl && ev.shiftKey && k === 'h') { ev.preventDefault(); openHarness(); return; }
  // Ctrl+1…7 show or hide the workspace modules (app-v4.md, section 6; 5 is Screen, 6 Research, 7 Document).
  if (ctrl && !ev.altKey && !ev.shiftKey && /^[1-7]$/.test(ev.key) && base() === 'run' && state.current) { ev.preventDefault(); toggleModule(+ev.key); return; }
  if (ctrl && k === 'n') { ev.preventDefault(); openNewTask(); }
  else if (ctrl && k === 'f') { ev.preventDefault(); openPalette(); }
  else if (ev.altKey && !ctrl && /^[1-9]$/.test(ev.key) && base() === 'run' && state.current) {
    ev.preventDefault();
    // Alt+1 is the conversation; Alt+2..6 open or focus Progress, Files, Technical, Usage, Context.
    openTab(['overview', 'progress', 'files', 'technical', 'usage', 'context', 'board', 'processes', 'research'][+ev.key - 1]);
  }
  else if (ctrl && k === 'l') { ev.preventDefault(); focusComposer(); }
  else if (ctrl && !ev.altKey && !ev.shiftKey && (ev.key === '/' || ev.code === 'Slash')) { ev.preventDefault(); toggleAside(); }
  else if (ctrl && k === 'b') { ev.preventDefault(); togglePanel('left'); }
  else if (ctrl && k === 'i') { ev.preventDefault(); togglePanel('right'); }
  // Ctrl+. puts the run's screen on the stage and back (app-v4.md 6a). Stop the run moved to
  // Ctrl+Shift+. so the stage key can never stop a run by mistake (the task menu and Ctrl+K keep Stop).
  else if (ctrl && (ev.code === 'Period' || k === '.' || k === '>')) {
    ev.preventDefault();
    if (ev.shiftKey) stopCurrent();
    else if (!(base() === 'run' && state.current && toggleStage())) toast('No screen to show large: this run has no browser shown here. Ctrl+Shift+. stops the run.');
  }
  else if (ctrl && k === ',') { ev.preventDefault(); openSettings(); }
  else if (k === 'escape') {
    if (screenStaged() && state.view === 'run') { ev.preventDefault(); leaveStage(); }
    else if (state.view === 'settings') { ev.preventDefault(); closeSettings(); }
    else if (window.innerWidth < 760 && state.panels.left) togglePanel('left');
  } else if (!ctrl && !ev.altKey && !ev.repeat && /^[1-9]$/.test(ev.key) && !typing()) {
    // A digit answers the approval or question on screen, but never a held key, never while typing,
    // and never in the first moment after the card appears (a keystroke meant for something else).
    const r = state.current && state.runs.get(state.current);
    const b = r && state.view === 'run' && keyTarget(ev.key, r.pending);
    if (b && !b.closest('[inert]')) {          // never a card that a document shown large covers
      ev.preventDefault();
      if (!keyCounts(ev, b)) { toast('Click anywhere in this window first, then press the key again.'); return; }
      armKey(ev, b); b.click();                    // this key presses this button only (gesture.js)
    }
  }
}

// --- the old and the new look (look.js) ---

const noteBox = () => document.getElementById('composer-continue');
/** The other look in this window, at the same place, with a half-written note kept. */
export function changeLook() {
  switchLook({ current: state.current, view: state.view, under: state.under, tab: state.tab, section: state.section, text: noteBox()?.value || '' });
}
export { openBeside };

/** After a switch: the task, page and note it left. false when there is nothing to go back to. */
async function resume(at) {
  if (!at || (at.current && !state.sessions.some((s) => s.id === at.current))) return false;
  if (at.current) { await loadRun(at.current).catch(() => {}); openTask(at.current, { tab: at.tab }); }
  if (at.view && at.view !== 'run') set({ view: at.view, under: at.under || 'run', section: at.section || state.section });
  else if (!at.current) touch('current');
  if (at.text) requestAnimationFrame(() => {
    const box = noteBox();
    if (box && !box.value) { box.value = at.text; box.dispatchEvent(new Event('input', { bubbles: true })); }
  });
  return true;
}

// --- boot ---

async function boot() {
  mountNav($('left'), $('bar-start'));
  mountTask($('run-view'));
  mountSettings();
  mountHarness($('main'));
  mountScheduled($('main'));
  on(['panels', 'current', 'view', 'sessions'], renderChrome);
  on(['view', 'current', 'tab', 'section', 'harnessTab', 'boot'], recordPlace);
  mountTooltips();
  // The mouse's back and forward buttons walk the same history.
  addEventListener('mouseup', (ev) => {
    if ((ev.button !== 3 && ev.button !== 4) || sheetOpen() || drawerOpen()) return;
    ev.preventDefault(); goHistory(ev.button === 3 ? -1 : 1);
  });
  on(['connection'], renderConnection);
  on(['theme', 'reduceMotion'], applyTheme);
  on(['glyph'], applyGlyph);
  applyTheme();
  renderChrome();
  showWindowControls();
  document.addEventListener('keydown', onKey);
  wireTextKeys();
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
  // The first view arrives whole: its events are fetched before it shows, then the shell fades out.
  if (await resume(takeCarried())) { /* the other look's place */ }
  else if (pick) { await loadRun(pick.id).catch(() => {}); openTask(pick.id); }
  else touch('current');
  requestAnimationFrame(() => requestAnimationFrame(ready));
  setInterval(() => { if (state.sessions.some((s) => isLive(s.status))) refreshSessions(); }, 15000);
  watchUpdates();
  const tellShell = linkShell(() => state.sessions, (words) => { toast(words, 'error'); stream.retryNow(); });
  on(['sessions'], tellShell); tellShell();
  // Back to the window: read everything again from the server (providers, keys, models,
  // workspaces, runs, updates); nothing is trusted from what this page held before.
  let lastRead = Date.now();
  const reread = () => {
    if (Date.now() - lastRead < 2000) return;
    lastRead = Date.now();
    refreshInfo().catch(() => {}); refreshSessions(); loadWorkspaces().catch(() => {}); checkUpdate(true);
  };
  addEventListener('focus', reread);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) reread(); });
}

function ready() { document.documentElement.classList.remove('booting'); }

function fatal(text) {
  ready();
  set({ boot: 'error', bootError: text });
  clear($('run-view'), h('div', { class: 'fatal' }, errorBox(text, () => location.reload())));
}

// Under 760 px the task list floats over the task: a click outside it, or picking a task, closes it.
document.addEventListener('click', (ev) => {
  if (window.innerWidth < 760 && state.panels.left && (ev.target.classList?.contains('frame') || ev.target.closest?.('.sb-main'))) togglePanel('left');
});

boot();

// Windows 11 snap layouts: resting on the maximise button shows them, as on any window
// (cuse/app/window.py Api.snap_layouts). Only in the desktop shell, after half a second.
{
  let timer = 0;
  document.addEventListener('pointerover', (ev) => {
    const b = ev.target.closest?.('.window-control.maximize');
    if (!b || typeof window.pywebview?.api?.snap_layouts !== 'function') return;
    clearTimeout(timer);
    timer = setTimeout(() => { if (b.matches(':hover')) window.pywebview.api.snap_layouts(); }, 500);
  });
  document.addEventListener('pointerout', (ev) => { if (ev.target.closest?.('.window-control.maximize')) clearTimeout(timer); });
}
