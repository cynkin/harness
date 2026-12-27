// The Screen module (docs/designs/app-v4.md, section 6a): the run's hidden or isolated browser, live,
// as a dockable module tied to the capsule. One element (`.sc`) moves between three places, the
// capsule's thumbnail, its module and the stage, and every move is that element growing (FLIP on
// --spring-smooth), never a cut. One frame stream feeds all three sizes (views/pane.js watchFrames),
// and Research's Browser view shares it.
//
// The server side is unchanged (cuse/app/pane.py, browser-pane.md): GET pane for
// {enabled, available, taken, mode, input, url}, the frame stream, take, give, input.
//
// States: none (no browser yet), connecting, live, taken, ended (the last frame at 40 %), off
// (the Settings switch), and own (the person's own isolated browser from Research, no run going).
import { h, clear, isLive } from '../dom.js';
import { state, on, run as runOf, currentSession, load, save } from '../store.js';
import { get, post, enc } from '../api.js';
import { toast, openSettings } from '../app.js';
import { zoomOf } from '../ui/pop.js';
import { armKey } from '../ui/gesture.js';
import { watchFrames, lastFrame, forgetFrame, drawFrame, bindInput } from './pane.js';
import { isBrowserKey, browserKeyName } from '../ui/keys.js';

let sid = null;              // the session shown
let info = null;             // GET pane
let busy = false;
let unwatch = null;          // the frame stream watcher
let frame = null;            // the newest frame of this browser
let wasLive = false, wasAvail = false;
let staged = false;
let lastClick = null;
const ranHere = new Set();   // sessions whose run's browser this window showed (for "run ended")
let hidden = !!load('cuse.screen.hidden', false);   // the person hid the module: it no longer arrives by itself
let o = {};
const el = {};

const calm = () => document.documentElement.classList.contains('reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;
const spring = (name) => {
  const cs = getComputedStyle(document.documentElement);
  return { duration: parseFloat(cs.getPropertyValue(`--dur-${name}`)) || 0, easing: cs.getPropertyValue(`--spring-${name}`).trim() || 'ease-out' };
};
const liveNow = () => !!sid && isLive(runOf(sid).status || (currentSession()?.id === sid ? currentSession()?.status : ''));

/** Builds the module's parts once; `panes` is the workspace (ui/panes.js), `ws` the task's section. */
export function mountScreen({ panes, ws, onChange, before }) {
  o = { panes, ws, onChange, before };
  el.url = h('span', { class: 'sc-url' });
  el.act = h('button', { class: 'sc-btn', type: 'button', onclick: () => act() });
  el.addr = h('div', { class: 'sc-addr' }, el.url, el.act);
  el.canvas = h('canvas', { class: 'sc-canvas', tabindex: '-1', 'aria-label': 'The run’s browser' });
  el.dot = h('span', { class: 'sc-dot' });
  el.caret = h('span', { class: 'sc-caret', hidden: true });
  el.ptr = h('span', { class: 'sc-ptr', 'aria-hidden': 'true', hidden: true }, el.dot, el.caret);
  el.cover = h('span', { class: 'sc-cover' }, h('span', null, 'The run ended'));
  el.frame = h('div', { class: 'sc-frame' }, el.canvas, el.ptr, el.cover);
  el.fit = h('div', { class: 'sc-fit' }, el.frame);
  el.note = h('p', { class: 'sc-note', 'aria-live': 'polite' });
  el.msg = h('p', { class: 'sc-msg' });
  el.root = h('div', { class: 'sc', dataset: { mode: 'none' } }, el.addr, el.fit, el.note, el.msg);
  // The capsule's 28 x 18 thumbnail: the same pictures, drawn small (2x for a sharp edge).
  el.thumb = h('canvas', { class: 'sc-thumb', width: 52, height: 32, 'aria-hidden': 'true' });
  // The stage: the centre of the task, the conversation at 360 px beside it.
  el.stage = h('section', { class: 'sc-stage', hidden: true, 'aria-label': 'Screen, shown large' });
  ws.append(el.stage);

  bindInput(el.canvas, (e) => send(e), () => !!info?.input && (mode() === 'taken' || mode() === 'own'));
  el.canvas.addEventListener('keydown', (ev) => { if (isBrowserKey(ev)) { ev.preventDefault(); ev.stopPropagation(); if (!ev.repeat) handBack(); } });
  on(['current', 'runstatus', 'sessions'], () => check());
  on(['research'], () => check(true));        // the person opened or closed a browser in Research
  on(['info'], () => draw());                  // the Settings switch
  setInterval(() => check(), 1000);
  new ResizeObserver(() => placeDot()).observe(el.frame);
}

/** The session the task view shows (null when none). */
export function showScreen(id) {
  if (id === sid) return;
  unstage(false);
  unwatch?.(); unwatch = null;
  sid = id; info = null; frame = null; lastClick = null;
  wasLive = liveNow(); wasAvail = false;
  draw();
  check(true);
}

/** The module's body (ui/panes.js renders it here); on the stage the element stays there. */
export function screenInto(body) {
  if (staged) { if (!body.querySelector('.sc-away')) clear(body, h('p', { class: 'sc-away' }, 'Shown large. Esc brings it back here.')); return; }
  if (body.firstChild !== el.root) clear(body, el.root);
  draw();
}

/** The person hid the module (its ✕, the Layout menu, Ctrl+5): it stops arriving by itself. */
export function screenClosed() { hidden = true; save('cuse.screen.hidden', true); }
/** The layout changed: a Screen module the person shows again arrives by itself again. */
export function screenLayout() { if (hidden && o.panes?.isOpen('screen')) { hidden = false; save('cuse.screen.hidden', false); } }

/** What the capsule draws (task.js capsuleOf): the live thumbnail, and whether the person has the browser. */
export function screenCapsule() {
  const m = mode();
  return { thumb: ['live', 'taken'].includes(m) && frame ? el.thumb : null, taken: m === 'taken', give: handBack };
}

export const screenStaged = () => staged;
const stageable = () => ['connecting', 'live', 'taken', 'ended', 'own'].includes(mode());

/** Ctrl+. : puts the screen on the stage, or returns it. False when there is no screen to put there. */
export function toggleStage() {
  if (staged) { unstage(); return true; }
  return stage();
}

/** The browser's key and the capsule's Hand back. False when the person does not have the browser. */
export function handBack() {
  if (mode() !== 'taken') return false;
  take(false);
  return true;
}

/** The key [desktop] browser_takeover, Ctrl+Alt+Pause at first (internal notes): takes the run's browser over, for a bot check, and hands it back.
 * It presses the Take over button itself, armed as this key's press (ui/gesture.js), so it does and
 * sends what a click there does. Only while that button offers it, only the person's own key, never a
 * held one; `mayTake` false (a sheet or Settings in front) leaves only the way back. True when used. */
export function browserKey(ev, { mayTake = true } = {}) {
  if (!isBrowserKey(ev) || ev.repeat) return false;  // held: its first press already did what it does
  if (handBack()) return true;
  if (!mayTake || !ev.isTrusted || info?.mode !== 'run' || !['live', 'connecting'].includes(mode()) || el.act.hidden || el.act.disabled) return false;
  if (!el.root.isConnected) growFromThumb();      // the person sees what they took
  armKey(ev, el.act);
  el.act.click();
  return true;
}

/** The capsule's thumbnail was clicked: it grows into the module. */
export function growFromThumb() {
  const from = el.thumb.isConnected ? el.thumb.getBoundingClientRect() : null;
  if (staged) return;
  if (hidden) { hidden = false; save('cuse.screen.hidden', false); }
  o.panes.reveal('screen', { focus: false });
  place();
  flip(el.frame, from);
}

// --- state ---

function mode() {
  if (!sid) return 'none';
  if (state.info?.config?.browser?.pane === false || info?.enabled === false) return 'off';
  if (info?.available && info.mode === 'own') return frame ? 'own' : 'connecting';
  if (info?.available) return info.taken ? 'taken' : frame ? 'live' : 'connecting';
  // The run ended: its last picture stays (not the person's own browser's, closed in Research).
  if (!liveNow() && ranHere.has(sid) && (frame || lastFrame(sid))) return 'ended';
  return 'none';
}

async function check(force = false) {
  if (busy || !sid) return;
  const id = sid;
  const live = liveNow();
  // A new run in this session: the last run's picture goes ("stays until the next run").
  if (live && !wasLive) { forgetFrame(id); frame = null; }
  wasLive = live;
  if (!live && !info?.available && !force) { draw(); return; }
  busy = true;
  let p = null;
  try { p = await get(`/api/sessions/${enc(id)}/pane`); } catch { p = info; }
  busy = false;
  if (id !== sid) return;
  info = p;
  const avail = !!p?.available && p.enabled !== false;
  if (avail && p.mode === 'run') ranHere.add(id);
  if (avail && p.mode === 'own') ranHere.delete(id);
  if (avail && !unwatch) watch();
  if (!avail && unwatch) { unwatch(); unwatch = null; }
  if (avail && !wasAvail) arrive();
  wasAvail = avail;
  draw();
}

function watch() {
  const id = sid;
  unwatch = watchFrames(id, {
    frame: (f) => { if (id !== sid) return; const first = !frame; frame = f; paint(f); if (first) { draw(); o.onChange?.(); } },
    end: () => { if (id === sid) { unwatch = null; draw(); o.onChange?.(); } },
  });
}

/** The browser opened: the module slides into its place, unless the person hid it. */
function arrive() {
  if (!info || info.mode !== 'run' || hidden || staged || !o.panes) return;
  const wasShown = o.panes.shown().includes('screen');
  if (!wasShown) o.panes.reveal('screen', { focus: false });
  place();
  if (!wasShown && !calm()) el.root.animate([{ opacity: 0, transform: 'translateX(16px)' }, { opacity: 1, transform: 'none' }], spring('smooth'));
}

/** The module's body holds the element unless it is on the stage. */
function place() {
  if (staged || !o.panes?.isOpen('screen')) return;
  const body = o.panes.body('screen');
  if (body.firstChild !== el.root) clear(body, el.root);
}

// --- drawing ---

function paint(f) {
  drawFrame(el.canvas, f);
  drawFrame(el.thumb, f, { fit: true });      // 52 x 32 pixels: drawn even before the capsule shows it
  el.root.style.setProperty('--ar', String(f.w / f.h));
  pointer(f);
}

function draw() {
  if (!el.root) return;
  const m = mode();
  el.root.dataset.mode = m;
  el.root.classList.toggle('on-stage', staged);
  const shows = !['none', 'off'].includes(m);
  el.addr.hidden = el.fit.hidden = el.note.hidden = !shows;
  el.msg.hidden = shows;
  if (!shows) {
    if (m === 'off') clear(el.msg, 'The browser view is off. ', h('button', { class: 'sc-link', type: 'button', onclick: () => openSettings('workspace') }, 'Turn it on in Settings'));
    else clear(el.msg, 'The browser appears here when the run opens one.');
    if (staged) unstage();
    return;
  }
  // The address, drawn as text (never the page's HTML): the host in --text, the rest in --text-2.
  const url = info?.url || lastUrl.get(sid) || '';
  if (url) lastUrl.set(sid, url);
  clear(el.url, ...address(url, m));
  el.url.title = url;
  const btn = { live: 'Take over', connecting: 'Take over', taken: 'Hand back', own: 'Close browser' }[m];
  el.act.hidden = !btn;
  if (btn) el.act.textContent = btn;
  el.act.disabled = m === 'connecting' && !info?.available;
  el.act.classList.toggle('give', m === 'taken');
  el.frame.classList.toggle('taken', m === 'taken');
  el.frame.classList.toggle('ended', m === 'ended');
  el.frame.classList.toggle('empty', m === 'connecting');
  if (m === 'ended' && !frame && lastFrame(sid)) { frame = lastFrame(sid); paint(frame); }
  if (m !== 'live' && m !== 'own') el.ptr.hidden = true;
  const kbd = (k) => h('span', { class: 'fkbd' }, k);
  el.act.title = m === 'taken' ? `Hand the browser back to the run (${browserKeyName()})` : m === 'live' ? `Take over: the run pauses, and your clicks and keys go to the page (${browserKeyName()})` : '';
  if (m === 'taken') clear(el.note, h('span', { class: 'fdot needs' }), h('span', { class: 'sc-note-text' }, 'Your clicks and keys go to the page'));
  else if (m === 'own') clear(el.note, h('span', { class: 'sc-note-text' }, 'Your isolated browser. Tabs, the address and searches are in Research.'));
  else if (m === 'ended') clear(el.note, staged ? [kbd('Esc'), h('span', null, 'brings the screen back to its panel')] : null);
  else clear(el.note, staged ? [kbd('Esc'), h('span', null, 'brings the screen back to its panel')] : [kbd('Ctrl .'), h('span', null, 'shows it large')]);
}
const lastUrl = new Map();

function address(url, m) {
  if (!url) return [h('span', { class: 'sc-url-wait' }, m === 'connecting' ? 'Opening the page…' : '')];
  try {
    const u = new URL(url);
    const rest = (u.pathname === '/' ? '' : u.pathname) + u.search;
    return [h('b', null, u.host.replace(/^www\./, '')), rest];
  } catch { return [url]; }
}

// The agent's pointer (live-view.md), when the stream carries it: a white dot; a click is a ring
// that spreads and fades; typing shows a small caret at the field.
function pointer(f) {
  const p = f?.pointer;
  const m = mode();
  el.ptr.hidden = !p || (m !== 'live');
  if (!p) return;
  el.ptr.style.setProperty('--x', String(p.x));
  el.ptr.style.setProperty('--y', String(p.y));
  el.caret.hidden = !p.typing;
  placeDot();
  if (p.click != null && p.click !== lastClick) {
    const first = lastClick === null;
    lastClick = p.click;
    if (!first && m === 'live') ring(p);
  }
}
function placeDot() {
  const r = el.frame.getBoundingClientRect(), z = zoomOf();
  const x = +el.ptr.style.getPropertyValue('--x') || 0, y = +el.ptr.style.getPropertyValue('--y') || 0;
  el.ptr.style.transform = `translate(${(x * r.width) / z}px, ${(y * r.height) / z}px)`;
}
function ring(p) {
  const r = el.frame.getBoundingClientRect(), z = zoomOf();
  const n = h('span', { class: 'sc-ring', 'aria-hidden': 'true', style: `transform: translate(${(p.x * r.width) / z}px, ${(p.y * r.height) / z}px)` }, h('i'));
  el.frame.append(n);
  if (calm()) { setTimeout(() => n.remove(), 400); return; }
  n.firstChild.animate([{ transform: 'scale(.4)', opacity: 1 }, { transform: 'scale(1.8)', opacity: 0 }], spring('snappy'))
    .finished.then(() => n.remove(), () => n.remove());
}

// --- actions ---

async function act() {
  const m = mode();
  if (m === 'own') { try { info = await post(`/api/sessions/${enc(sid)}/pane/close`); } catch (e) { toast(e.message, 'error'); } check(true); return; }
  take(m !== 'taken');
}

async function take(on) {
  if (!sid) return;
  try {
    info = await post(`/api/sessions/${enc(sid)}/pane/${on ? 'take' : 'give'}`);
    if (on && info?.taken) el.canvas.focus({ preventScroll: true });
  } catch (e) { toast(e.message, 'error'); }
  draw();
  o.onChange?.();
  check(true);
}

async function send(e) {
  try { await post(`/api/sessions/${enc(sid)}/pane/input`, e); } catch (err) { toast(err.message, 'error'); }
}

// --- the moves: thumbnail -> module -> stage, each the same element growing ---

/** FLIP: `node` is in its new place now; it animates from the rectangle it had (`from`). */
function flip(node, from) {
  if (!from?.width || calm() || !node.isConnected) return;
  const to = node.getBoundingClientRect();
  if (!to.width || !to.height) return;
  const z = zoomOf();
  for (const a of node.getAnimations()) a.cancel();
  node.animate([
    { transformOrigin: '0 0', transform: `translate(${(from.left - to.left) / z}px, ${(from.top - to.top) / z}px) scale(${from.width / to.width}, ${from.height / to.height})` },
    { transformOrigin: '0 0', transform: 'none' },
  ], spring('smooth'));
  for (const n of [el.addr, el.note]) if (!n.hidden) n.animate([{ opacity: 0 }, { opacity: 1 }], spring('smooth'));
}

function stage() {
  if (staged || !stageable()) return false;
  o.before?.();                      // a document shown large makes way
  // Measured before the move; getBoundingClientRect includes a running animation, so a move
  // started mid-flight starts from where the screen is (interruptible).
  const from = el.frame.isConnected ? el.frame.getBoundingClientRect() : el.thumb.isConnected ? el.thumb.getBoundingClientRect() : null;
  staged = true;
  o.ws.classList.add('staged');
  el.stage.hidden = false;
  clear(el.stage, el.root);
  if (o.panes.isOpen('screen')) screenInto(o.panes.body('screen'));
  draw();
  if (frame) placeDot();
  flip(el.frame, from);
  o.onChange?.();
  return true;
}

function unstage(animate = true) {
  if (!staged) return false;
  const from = el.frame.getBoundingClientRect();
  staged = false;
  o.ws.classList.remove('staged');
  el.stage.hidden = true;
  if (o.panes.isOpen('screen')) {
    const body = o.panes.body('screen');
    clear(body, el.root);
    draw();
    if (animate) flip(el.frame, from);
  } else {
    el.root.remove();
    draw();
    // The module is hidden: the screen shrinks back into the capsule's thumbnail.
    if (animate && el.thumb.isConnected && !calm()) {
      const to = el.thumb.getBoundingClientRect(), z = zoomOf();
      if (to.width) el.thumb.animate([{ transformOrigin: '0 0', transform: `translate(${(from.left - to.left) / z}px, ${(from.top - to.top) / z}px) scale(${from.width / to.width}, ${from.height / to.height})` },
        { transformOrigin: '0 0', transform: 'none' }], spring('smooth'));
    }
  }
  if (frame) placeDot();
  o.onChange?.();
  return true;
}
export { unstage as leaveStage };
