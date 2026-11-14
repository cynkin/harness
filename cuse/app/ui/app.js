// The app: boot, the event stream, panels, theme, keyboard. Views live in views/.
import { h, clear, iconButton, isLive } from './dom.js';
import { icon } from './icons.js';
import { state, set, on, touch, save, run as runOf, currentSession } from './store.js';
import { get, post, enc, hasToken, openStream } from './api.js';
import { mountRun, stopCurrent, focusComposer, errorBox, answer } from './views/run.js';
import { mountSessions, focusSearch } from './views/sessions.js';
import { mountInspector } from './views/inspector.js';
import { mountSettings } from './views/settings.js';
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
    .then((sessions) => set({ sessions, sessionsStatus: 'ready' }))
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

export function togglePanel(side) {
  set({ panels: { ...state.panels, [side]: !state.panels[side] } });
  save('cuse.panels', state.panels);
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
        if (m.session === state.current) touch('events');
      }
    }
    if (m.event.type === 'end') refreshSessions();
  } else if (m.type === 'status') {
    if (r) r.status = m.status;
    const s = state.sessions.find((x) => x.id === m.session);
    if (s) s.status = m.status; else refreshSessions();
    touch('sessions', 'runstatus');
    if (!isLive(m.status)) refreshSessions();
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
  $('strip').hidden = !!state.panels.left;
  $('right').hidden = !state.panels.right;
  const s = currentSession();
  $('title').textContent = state.view === 'settings' ? 'Settings' : s ? s.goal : state.current ? '' : 'New task';
  document.title = state.view === 'settings' ? 'Settings · cuse' : s ? `${s.goal.slice(0, 60)} · cuse` : 'cuse';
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

function applyTheme() {
  const t = state.theme;
  if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
}

// --- keyboard ---

function onKey(ev) {
  const ctrl = ev.ctrlKey || ev.metaKey;
  const k = ev.key.toLowerCase();
  if (ctrl && k === 'k') { ev.preventDefault(); if (sheetOpen()) closeSheet(); else openPalette(); return; }
  if (sheetOpen()) return;
  if (ctrl && k === 'n') { ev.preventDefault(); openNewTask(); }
  else if (ctrl && k === 'f') { ev.preventDefault(); if (!state.panels.left) togglePanel('left'); requestAnimationFrame(focusSearch); }
  else if (ctrl && k === 'b') { ev.preventDefault(); togglePanel('left'); }
  else if (ctrl && k === 'i') { ev.preventDefault(); togglePanel('right'); }
  else if (ctrl && k === '.') { ev.preventDefault(); stopCurrent(); }
  else if (ctrl && k === ',') { ev.preventDefault(); openSettings(); }
  else if (k === 'escape') {
    if (state.view === 'settings') { ev.preventDefault(); closeSettings(); }
    else if (window.innerWidth < 1100 && state.panels.right) togglePanel('right');
  } else if (!ctrl && !ev.altKey && /^[1-4]$/.test(ev.key) && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || '')) {
    const r = state.current && state.runs.get(state.current);
    const q = r?.pending.find((p) => p.kind === 'approval');
    if (q && state.view === 'run') { ev.preventDefault(); answer(q.id, { answer: ['once', 'session', 'always', 'no'][+ev.key - 1] }); }
  }
}

// --- boot ---

async function boot() {
  $('topbar-left').append(iconButton('panelLeft', 'Show or hide runs (Ctrl+B)', () => togglePanel('left'), { id: 'toggle-left', 'aria-pressed': 'true' }));
  $('topbar-right').append(iconButton('panelRight', 'Show or hide the inspector (Ctrl+I)', () => togglePanel('right'), { id: 'toggle-right', 'aria-pressed': 'false' }));
  mountRun($('run-view'));
  mountSessions($('left'), $('strip'));
  mountInspector($('right'));
  mountSettings($('main'));
  on(['panels', 'current', 'view', 'sessions'], renderChrome);
  on(['connection'], renderConnection);
  on(['theme'], applyTheme);
  applyTheme();
  renderChrome();
  document.addEventListener('keydown', onKey);
  matchMedia('(max-width: 1099px)').addEventListener('change', renderChrome);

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
}

function fatal(text) {
  set({ boot: 'error', bootError: text });
  clear($('run-view'), h('div', { class: 'column fatal' }, errorBox(text, () => location.reload())));
}

// Under 1100 px the inspector floats over the run: a click on the dimmed run closes it.
document.addEventListener('click', (ev) => {
  if (window.innerWidth < 1100 && state.panels.right && ev.target.classList?.contains('frame')) togglePanel('right');
});

boot();
