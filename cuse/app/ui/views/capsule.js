// The capsule (docs/designs/app-looks.md): one element in the bar's centre that says whose turn it
// is and morphs between states. Its width follows its content (--spring-bouncy); a click goes to
// what it speaks of: the current step, or the question. The question itself sits on the message box
// (task.js), so the work it is about stays in sight.
//
// draw(model) takes one of (task.js derives it from the run's real state):
//   null                                   no run shown: hidden
//   { kind: 'running', glyph, text, step, bg, thumb, stop }   thumb: the Screen's live canvas, or null
//   { kind: 'taken', thumb, give }        the person has the run's browser (app-v4.md 6a)
//   { kind: 'needs', ask, line }           ask: 'question' or not
//   { kind: 'paused', key, resume }
//   { kind: 'done', time }
//   { kind: 'stopped', word, failed }
import { h, clear, basename } from '../dom.js';
import { icon } from '../icons.js';
import { keyLabel, browserKeyName } from '../ui/keys.js';
import { mark } from '../ui/mark.js';
import { calm } from '../ui/motion.js';

let el = null;
let sig = '';
let opts = {};

export function mountCapsule(slot, o = {}) {
  opts = o;
  el = { cap: h('div', { class: 'cap', role: 'group', 'aria-label': 'Run state' }) };
  slot.append(el.cap);
}

export { keyLabel };

/** "9s", "1m 7s", "2h 5m": the capsule's and the ended line's short time. */
export function shortTime(s) {
  if (s == null || Number.isNaN(+s)) return '';
  s = Math.max(0, Math.round(+s));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60), r = s % 60;
  if (m < 60) return r ? `${m}m ${r}s` : `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

const host = (u) => { try { return new URL(u).host.replace(/^www\./, ''); } catch { return ''; } };
// What the agent is doing, in the present tense, for the running capsule.
const DOING = {
  browser_open: (a) => (host(a.url) ? `Opening ${host(a.url)}` : 'Opening a page'),
  browser_click: () => 'Clicking in the browser',
  browser_fill: () => 'Typing in the browser',
  browser_fill_form: () => 'Filling a form',
  browser_select: () => 'Choosing in the browser',
  browser_upload: () => 'Attaching a file',
  browser_read: () => 'Reading the page',
  browser_scroll: () => 'Scrolling the page',
  browser_key: () => 'Pressing keys in the browser',
  browser_find: () => 'Looking on the page',
  browser_tabs: () => 'Switching tabs',
  browser_dialog: () => 'Answering a dialog',
  web_fetch: (a) => (host(a.url) ? `Fetching ${host(a.url)}` : 'Fetching a page'),
  web_search: () => 'Searching the web',
  web_crawl: (a) => (host(a.url) ? `Crawling ${host(a.url)}` : 'Crawling a site'),
  web_extract: () => 'Extracting rows',
  download: () => 'Downloading',
  shell_run: () => 'Running a command',
  bash_run: () => 'Running a command',
  terminal_send: () => 'Running a command',
  remote_run: () => 'Running a command on another PC',
  run_code: () => 'Running a short program',
  shell_output: () => 'Reading a command’s output',
  read_file: (a) => (a.path ? `Reading ${basename(a.path)}` : 'Reading a file'),
  write_file: (a) => (a.path ? `Writing ${basename(a.path)}` : 'Writing a file'),
  edit_file: (a) => (a.path ? `Editing ${basename(a.path)}` : 'Editing a file'),
  move_file: () => 'Moving a file',
  list_dir: () => 'Looking in a folder',
  find_files: () => 'Looking for files',
  search_text: () => 'Searching files',
  delegate: () => 'Working with a sub-agent',
  wait: () => 'Waiting',
  look: () => 'Looking at the screen',
  screenshot: () => 'Looking at the screen',
  note: () => 'Making a note',
  remember: () => 'Saving to memory',
  update_plan: () => 'Planning',
  ask_user: () => 'Asking you',
};
/** The running line for a tool call: "Opening amazon.in", "Running a command". */
export function doing(name, args) {
  const a = args && typeof args === 'object' ? args : {};
  const f = DOING[name];
  if (f) { try { return f(a); } catch { /* fall through */ } }
  const app = a.app || a.name || a.title || a.window || '';
  if (String(name || '').startsWith('app_')) return /fill|key|type/.test(name) ? `Typing in ${app || 'an app'}` : /read/.test(name) ? `Reading ${app || 'a window'}` : `Working in ${app || 'an app'}`;
  if (String(name || '').startsWith('browser_')) return 'Working in the browser';
  return 'Working';
}

function content(m) {
  // The live thumbnail (app-v4.md 6a) is the Screen module's own canvas, drawn from the one frame
  // stream; a click on it grows it into the module.
  const thumb = () => (m.thumb ? h('span', { class: 'cap-thumb live', title: 'Show the screen', 'aria-hidden': 'true' }, m.thumb) : null);
  const main = (tip, go, ...kids) => h('button', {
    class: 'cap-main', type: 'button', title: tip,
    onclick: (ev) => (ev.target.closest?.('.cap-thumb.live') ? opts.onThumb?.() : go?.()),
  }, ...kids);
  const step = 'Go to the current step', jump = () => opts.onJump?.();
  const text = (t) => h('span', { class: 'cap-text' }, t);
  const meta = (t) => (t ? h('span', { class: 'cap-meta' }, t) : null);
  const act = (label, title, fn, ic) => h('button', { class: 'cap-act', type: 'button', title, onclick: fn }, ic ? icon(ic) : null, label);
  if (m.kind === 'running') {
    return [main(step, jump, thumb(), mark('run'), text(m.text), meta(`step ${m.step}`)),
      m.bg ? h('button', { class: 'cap-bg', type: 'button', onclick: () => opts.onBackground?.(), title: 'Open what runs in the background' }, `${m.bg} in background`) : null,
      m.stop ? act('Stop', 'Stop the run (Ctrl+Shift+.)', () => m.stop(), 'stop') : null];
  }
  if (m.kind === 'taken') return [main(step, jump, thumb(), mark('need'), text('You have the browser')), act('Hand back', `Hand the browser back to the run (${browserKeyName()})`, () => m.give?.())];
  if (m.kind === 'needs') return [main('Go to what it asks', () => opts.onAsk?.(), mark(m.ask === 'question' ? 'ask' : 'need'), text(m.line || 'Waiting for you'))];
  if (m.kind === 'paused') {
    return [main(step, jump, mark('pause'), text('Paused for you'), m.key ? h('span', { class: 'fkbd', title: 'This key hands it back' }, m.key) : null),
      !m.key && m.resume ? act('Resume', 'Resume the run', () => m.resume()) : null];
  }
  if (m.kind === 'done') return [main('Go to the answer', jump, mark('ok'), text(m.time ? `Done in ${m.time}` : 'Done'))];
  if (m.kind === 'stopped') return [main('Go to how it ended', jump, mark(m.failed ? 'fail' : 'stop'), text(m.word || 'Stopped'))];
  return [];
}

/** Draws the capsule for the run shown; nothing changes on screen when the state is the same. */
export function drawCapsule(m) {
  if (!el) return;
  // 'none' for no capsule, so the first draw always happens.
  const s = m ? JSON.stringify([m.kind, m.text, m.step, m.bg, m.line, m.ask, m.key, m.time, m.word, m.failed, !!m.resume, !!m.stop, !!m.thumb]) : 'none';
  if (s === sig) return;
  sig = s;
  const cap = el.cap;
  const kind = cap.dataset.kind;
  const from = cap.classList.contains('in') ? cap.getBoundingClientRect().width : 0;
  if (!m) { cap.classList.remove('in'); cap.setAttribute('aria-hidden', 'true'); cap.inert = true; return; }
  // Its focus stays on it through a redraw.
  const had = cap.contains(document.activeElement);
  clear(cap, content(m));
  cap.dataset.kind = m.kind;
  cap.classList.toggle('failed', !!m.failed);
  cap.classList.toggle('changed', !!from && kind !== m.kind);      // the new words rise in; a tick is drawn
  if (had) cap.querySelector('.cap-main')?.focus({ preventScroll: true });
  cap.removeAttribute('aria-hidden'); cap.inert = false;
  // The width morph: from the old width to the new content's, on the bouncy spring.
  cap.style.width = '';
  const to = cap.getBoundingClientRect().width;
  if (from && Math.abs(from - to) > 0.5 && !calm()) {
    cap.style.width = `${from}px`;
    void cap.offsetWidth;
    cap.style.width = `${to}px`;
  }
  if (!cap.classList.contains('in')) requestAnimationFrame(() => cap.classList.add('in'));
}
