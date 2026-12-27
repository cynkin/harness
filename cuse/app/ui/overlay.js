// The floating approval (docs/designs/app-v4.md, section 7 and Safety).
//
// The desktop shell keeps this page in a small hidden window ("approval", 360 x 120, always on top,
// never taking the focus, left out of screen captures). The page follows the event stream itself:
// while any run has an open request it tells the shell "cuse-overlay-want" true, and the shell
// shows the window at the bottom right of the screen the cuse window is on whenever that window
// is not in front. When the last request is settled (answered here, in the app, from the phone,
// or run out), it says false and the window goes.
//
// Answering here posts to /api/requests/{rid}, exactly as the card in the app does: no other
// answer path. A button answers only when the person's own pointer went down on it (gesture.js);
// the server checks the press again (answer_guard.py). A click on the card's body brings cuse to
// the front (the shell, on "cuse-overlay-front").
//
// ?preview=approval|question|choices draws a sample card with no server (screenshots).
import { h, clear } from './dom.js';
import { post, enc, openStream, hasToken } from './api.js';
import { summarize, askTitle } from './summary.js';
import * as gesture from './ui/gesture.js';

const params = new URLSearchParams(location.search);
const PREVIEW = params.get('preview') || '';
const root = document.getElementById('ov');
const pending = new Map();          // request id -> request, oldest first
const sending = new Set();          // ids answered here, waiting for the server
let note = '';                      // why the last answer here was not taken
let noteFor = '';

const emit = (name, payload) => {
  try { window.__TAURI__?.event?.emit(name, payload)?.catch?.(() => {}); } catch { /* no shell */ }
};
const want = () => emit('cuse-overlay-want', pending.size > 0);

const SAMPLES = {
  approval: { id: 'p1', kind: 'approval', tool: 'shell_run', what: 'shell run: Invoke-WebRequest',
    args: { command: 'Invoke-WebRequest https://www.python.org/ftp/python/3.14.1/python-3.14.1-amd64.exe -OutFile $HOME\\Downloads\\python.exe' } },
  question: { id: 'p2', kind: 'question', question: 'Which Wi-Fi network should it join: the one upstairs or the one in the office?' },
  choices: { id: 'p3', kind: 'question', question: 'Which size of the report do you want?', options: ['Short', 'Full', 'Both'] },
};

/** The exact target, as the card in the app shows it. */
export function subject(q) {
  const a = q.args || {};
  return String(a.command ?? a.cmd ?? a.path ?? a.url ?? q.what ?? summarize(q.tool, a, '').text ?? '');
}

/** Short choices fit as buttons in the window; otherwise the person answers in cuse. */
export const fits = (options) => Array.isArray(options) && options.length > 0 && options.length <= 3
  && options.every((o) => String(o).length <= 18) && options.join('').length <= 36;

function answer(q, body, buttons) {
  if (sending.has(q.id) || PREVIEW) return;
  sending.add(q.id);
  buttons.forEach((b) => { b.disabled = true; });
  post(`/api/requests/${enc(q.id)}`, body).then(() => {
    pending.delete(q.id);
    draw(); want();
  }, (e) => {
    note = e.message || 'The answer did not reach cuse.';
    noteFor = q.id;
    draw();
  }).finally(() => { sending.delete(q.id); buttons.forEach((b) => { b.disabled = false; }); });
}

// A button that acts only on the person's own press on it (a bare click, as UI Automation's
// Invoke makes, does nothing).
function choice(label, kind, act) {
  const b = h('button', { class: `ov-btn${kind ? ` ${kind}` : ''}`, type: 'button', title: label }, label);
  b.addEventListener('click', (ev) => {
    ev.stopPropagation();
    if (gesture.byHand(b, { keys: false })) act();      // pointer only: the overlay has no keys
  });
  return b;
}

let longFor = null;       // the approval whose words did not fit on its line
function draw() {
  const q = pending.values().next().value;
  if (!q) { clear(root); return; }
  const more = pending.size > 1 ? h('span', { class: 'ov-more', title: `${pending.size - 1} more waiting` }, `+${pending.size - 1}`) : null;
  const why = noteFor === q.id && note ? h('p', { class: 'ov-note', role: 'status', title: note }, note) : null;
  let title, line, actions;
  if (q.kind === 'approval') {
    title = askTitle(q.tool, summarize(q.tool, q.args || {}, ''));
    const text = subject(q);
    line = why || h('p', { class: 'ov-target', title: text }, text);
    // One line is all there is room for: what does not fit is read in cuse before it is allowed.
    const cut = longFor === q.id || text.includes('\n');
    const btns = [];
    const pick = (a) => () => answer(q, { answer: a }, btns);
    if (cut) btns.push(choice('Read all of it in cuse', 'primary', () => emit('cuse-overlay-front', null)));
    else btns.push(choice('Allow once', 'primary', pick('once')), choice('Allow for this run', '', pick('session')));
    btns.push(choice('No', '', pick('no')));
    actions = btns;
  } else {
    title = 'The agent asks';
    const text = String(q.question || '').split('\n').find((x) => x.trim()) || '';
    line = why || h('p', { class: 'ov-target words', title: text }, text);
    const btns = [];
    if (fits(q.options) && !q.multi) {
      for (const o of q.options) btns.push(choice(String(o), '', () => answer(q, { text: String(o) }, btns)));
    } else {
      btns.push(choice('Answer in cuse', 'primary', () => emit('cuse-overlay-front', null)));
    }
    btns.push(h('span', { class: 'ov-spacer' }), choice("Don't answer", 'quiet', () => answer(q, { text: '', answer: 'no' }, btns.filter((b) => b.tagName === 'BUTTON'))));
    actions = btns;
  }
  clear(root,
    h('div', { class: 'ov-head' }, h('span', { class: 'ov-dot', 'aria-hidden': 'true' }), h('span', { class: 'ov-title', title }, title), more),
    line,
    h('div', { class: 'ov-actions' }, actions));
  if (q.kind === 'approval' && !why && longFor !== q.id && line.scrollWidth > line.clientWidth + 1) { longFor = q.id; draw(); }
}

// The body (not a button) brings cuse to the front.
root.addEventListener('click', (ev) => { if (!ev.target.closest?.('button')) emit('cuse-overlay-front', null); });

// The theme as the app's (the same storage), read again each time the window shows.
function theme() {
  const forced = params.get('theme');
  let t = forced;
  try { t = t || JSON.parse(localStorage.getItem('cuse.theme')); } catch { /* storage off */ }
  if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
}

// Comes in on the bouncy spring each time the window shows (interruptible: a transition).
function arrive() {
  root.classList.remove('in');
  void root.offsetWidth;
  requestAnimationFrame(() => requestAnimationFrame(() => root.classList.add('in')));
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { root.classList.remove('in'); note = ''; return; }
  theme(); arrive();
});

theme();
if (PREVIEW) {
  const q = SAMPLES[PREVIEW] || SAMPLES.approval;
  pending.set(q.id, q);
  if (params.get('more')) pending.set('p9', SAMPLES.question);
  draw(); arrive();
} else if (hasToken()) {
  openStream((m) => {
    if (m.type === 'request' && m.request?.id) { pending.set(m.request.id, m.request); draw(); want(); }
    else if (m.type === 'settled') { pending.delete(m.id); if (noteFor === m.id) note = ''; draw(); want(); }
  }, (state) => {
    // Reconnected: the server says the open requests again first (runs.hello), so start clean.
    if (state === 'open') { pending.clear(); draw(); want(); }
  });
  if (!document.hidden) arrive();
}
