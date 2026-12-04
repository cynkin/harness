// The capsule (docs/designs/app-v4.md, section 3): one element in the bar's centre that says whose
// turn it is and morphs between states. Its width follows its content (--spring-bouncy); a click
// scrolls the conversation to the current step. When the run needs the person it grows down into
// the approval card over a dimmed page; Esc or a click on the dim folds the card back into the
// capsule, and a click on the capsule opens it again. The cards themselves come from run.js
// (approvalCard, questionCard), so answering works as before: the buttons, keys 1 to 3, the guard.
//
// draw(model) takes one of (task.js derives it from the run's real state):
//   null                                   no run shown: hidden
//   { kind: 'running', glyph, text, step, bg, thumb }   thumb: the Screen's live canvas, or null
//   { kind: 'taken', thumb, give }        the person has the run's browser (app-v4.md 6a)
//   { kind: 'needs', cards: [Node], line, foot }   cards empty: the plan waits, or no request yet
//   { kind: 'paused', key, resume }
//   { kind: 'done', time, key }            fades out 2.5 s after it first shows
//   { kind: 'stopped', word }              stays until the next run
import { h, clear, basename } from '../dom.js';
import { icon } from '../icons.js';
import { sheetOpen } from './sheets.js';

const DONE_FOR = 2500;            // ms the done capsule stays before it fades (section 3)

let el = null;
let sig = '';
let opts = {};
let doneSeen = new Map();         // done key -> time it first showed
let doneTimer = 0;
const folded = new Set();         // request ids whose card the person folded into the capsule
let shownCards = [];              // the cards in the open card, to fold them

const calm = () => document.documentElement.classList.contains('reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;

export function mountCapsule(slot, layer, o = {}) {
  opts = o;
  el = { slot, layer };
  el.cap = h('div', { class: 'cap', role: 'group', 'aria-label': 'Run state' });
  slot.append(el.cap);
  el.scrim = h('div', { class: 'cap-scrim', onclick: () => fold() });
  el.card = h('div', { class: 'cap-card', role: 'group', 'aria-label': 'Needs you' });
  layer.append(el.scrim, el.card);
  document.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Escape' || !layer.classList.contains('open') || sheetOpen()) return;
    if (document.activeElement?.closest?.('.menu-pop,.sel-pop,[data-sel]')) return;
    ev.preventDefault(); fold();
  });
}

/** "alt+x" -> "Alt X", "ctrl+alt+pause" -> "Ctrl Alt Pause". */
export const keyLabel = (k) => String(k || '').split('+').map((p) => p.trim()).filter(Boolean)
  .map((p) => (p.length === 1 ? p.toUpperCase() : p.charAt(0).toUpperCase() + p.slice(1).toLowerCase())).join(' ');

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

const dot = (kind) => h('span', { class: `fdot ${kind}`, 'aria-hidden': 'true' });

function content(m) {
  const folded = m.kind === 'needs' && m.cards.length;
  // The live thumbnail (app-v4.md 6a) is the Screen module's own canvas, drawn from the one frame
  // stream; a click on it grows it into the module. Without a browser it is the tool's glyph.
  const thumb = () => (m.thumb
    ? h('span', { class: 'cap-thumb live', title: 'Show the screen', 'aria-hidden': 'true' }, m.thumb)
    : h('span', { class: 'cap-thumb', 'aria-hidden': 'true' }, icon(m.glyph || 'spark')));
  const main = (cls, ...kids) => h('button', {
    class: `cap-main${cls ? ` ${cls}` : ''}`, type: 'button',
    onclick: (ev) => (ev.target.closest?.('.cap-thumb.live') ? opts.onThumb?.() : folded ? unfold() : opts.onJump?.()),
    title: folded ? 'Open what it asks' : 'Go to the current step',
  }, ...kids);
  if (m.kind === 'running') {
    return [main('', thumb(), dot('run'),
      h('span', { class: 'cap-text' }, m.text), h('span', { class: 'cap-meta' }, `· step ${m.step}`)),
    m.bg ? h('button', { class: 'cap-bg', type: 'button', onclick: () => opts.onBackground?.(), title: 'Open what runs in the background' }, `· ${m.bg} in background`) : null];
  }
  if (m.kind === 'taken') {
    return [main(m.thumb ? '' : 'textonly', m.thumb ? thumb() : null, dot('needs'), h('span', { class: 'cap-text' }, 'You have the browser')),
      h('button', { class: 'cap-hand', type: 'button', title: 'Hand the browser back to the run (Ctrl Alt Pause)', onclick: () => m.give?.() }, 'Hand back')];
  }
  if (m.kind === 'needs') {
    return [main('textonly', dot('needs'), h('span', { class: 'cap-text' }, m.cards.length ? 'Needs you' : (m.line || 'Needs you')),
      m.cards.length && m.line ? h('span', { class: 'cap-meta' }, `· ${m.line}`) : null)];
  }
  if (m.kind === 'paused') {
    return [main('textonly', dot('paused'), h('span', { class: 'cap-text' }, 'Paused for you'), m.key ? h('span', { class: 'fkbd', title: 'This key hands it back' }, m.key) : null),
      !m.key && m.resume ? h('button', { class: 'cap-hand', type: 'button', onclick: () => m.resume() }, 'Resume') : null];
  }
  if (m.kind === 'done') return [main('textonly', h('span', { class: 'cap-text' }, 'Done'), m.time ? h('span', { class: 'cap-meta' }, `· ${m.time}`) : null)];
  if (m.kind === 'stopped') return [main('textonly', dot('bad'), h('span', { class: 'cap-text' }, m.word || 'Stopped'))];
  return [];
}

/** Draws the capsule for the run shown; nothing changes on screen when the state is the same. */
export function drawCapsule(model) {
  if (!el) return;
  let m = model;
  // Done: shows, then fades out after 2.5 s; reopening the task later shows it again.
  if (m?.kind === 'done') {
    if (!doneSeen.has(m.key)) { doneSeen = new Map([[m.key, performance.now()]]); }
    const left = DONE_FOR - (performance.now() - doneSeen.get(m.key));
    clearTimeout(doneTimer);
    if (left <= 0) m = null;
    else doneTimer = setTimeout(() => { sig = ''; drawCapsule(model); }, left + 20);
  } else { doneSeen = new Map(); clearTimeout(doneTimer); }
  // Needs you: the cards open over the page unless the person folded them.
  const cards = m?.kind === 'needs' ? m.cards : [];
  const open = cards.some((c) => !folded.has(c.dataset.rid));
  drawCard(open ? cards : [], m);
  // 'none' for no capsule, so a reset sig ('') always redraws, the done fade-out included.
  const s = m ? JSON.stringify([m.kind, m.text, m.step, m.bg, m.glyph, m.line, m.key, m.time, m.word, open, !!m.resume, !!m.thumb]) : 'none';
  if (s === sig) return;
  sig = s;
  const cap = el.cap;
  const visible = !!m && !open;
  const from = cap.classList.contains('in') ? cap.getBoundingClientRect().width : 0;
  if (m) {
    clear(cap, content(m));
    cap.dataset.kind = m.kind;
  }
  if (!visible) { cap.classList.remove('in'); cap.setAttribute('aria-hidden', 'true'); cap.inert = true; return; }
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

function drawCard(cards, m) {
  const layer = el.layer;
  const ids = cards.map((c) => c.dataset.rid).join(',');
  if (ids === layer.dataset.ids) return;
  layer.dataset.ids = ids;
  shownCards = cards;
  if (!cards.length) {
    // Folds back up into the capsule; the cards leave the page so keys 1 to 3 answer nothing hidden.
    layer.classList.remove('open');
    const gone = () => { if (!layer.classList.contains('open')) clear(el.card); };
    if (calm()) gone(); else setTimeout(gone, 320);
    return;
  }
  // The foot: the task and its step at the left, the card's own "No answer in … counts as …"
  // line at the right (copied; the card's copy is hidden here).
  const timeout = cards.map((c) => c.querySelector('.card-timeout')?.textContent).find(Boolean) || '';
  const foot = h('div', { class: 'cap-foot' }, h('span', { class: 'ell' }, m.foot || ''), timeout ? h('span', null, timeout) : null);
  clear(el.card, cards, foot);
  void el.card.offsetWidth;
  layer.classList.add('open');
}

/** Folds the open card into the capsule (Esc, or a click on the dim). */
export function fold() {
  for (const c of shownCards) folded.add(c.dataset.rid);
  sig = '';
  opts.onChange?.();
}

/** Opens the folded card again (a click on the needs-you capsule). */
export function unfold() {
  folded.clear();
  sig = '';
  opts.onChange?.();
}
