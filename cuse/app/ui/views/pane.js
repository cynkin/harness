// The browser pane (docs/designs/browser-pane.md): the run's hidden or isolated tab, drawn from
// the server's frame stream, with Take over / Hand back. Only pictures are drawn (a canvas, never
// the page's HTML). While taken over, clicks, the wheel and keys on the canvas go to the tab.
import { h, isLive } from '../dom.js';
import { icon } from '../icons.js';
import { state, on, run as runOf, currentSession } from '../store.js';
import { get, post, enc, fetchStream } from '../api.js';

let el = {};
let info = null;            // GET /api/sessions/<sid>/pane: {enabled, available, taken}
let sid = null;             // the session the pane is for
let open = false;
let reader = null;          // the frame stream's AbortController
let size = { w: 0, h: 0 };
let busy = false;

const CSS = `
.bpane { position: fixed; right: 12px; bottom: 12px; width: min(46vw, 760px); z-index: 40; display: flex; flex-direction: column;
  background: var(--bg-raised); border: 1px solid var(--line-strong); border-radius: var(--r, 8px); box-shadow: 0 8px 28px rgba(0,0,0,.25); overflow: hidden; }
.bpane[hidden] { display: none; }
.bpane-head { display: flex; align-items: center; gap: 8px; padding: 6px 8px; border-bottom: 1px solid var(--line); color: var(--text-2); font-size: 12px; }
.bpane-head .grow { flex: 1; }
.bpane-head button { border: 1px solid var(--line-strong); border-radius: 6px; padding: 3px 10px; background: var(--bg); color: var(--text); }
.bpane-head button.take { background: var(--accent); color: var(--bg); border-color: var(--accent); }
.bpane-head .x { border: 0; background: none; padding: 2px; color: var(--text-2); }
.bpane canvas { width: 100%; height: auto; display: block; background: var(--bg-sunk); outline: none; }
.bpane.taken canvas { box-shadow: inset 0 0 0 3px var(--warn); cursor: default; }
.bpane:not(.taken) canvas { cursor: not-allowed; }
.bpane-note { padding: 18px; color: var(--text-3); font-size: 12px; text-align: center; }`;

export function mountBrowserPane() {
  document.head.append(h('style', null, CSS));
  el.canvas = h('canvas', { tabindex: '-1', 'aria-label': 'The hidden browser' });
  el.ctx = el.canvas.getContext('2d');
  el.who = h('span', { class: 'grow', 'aria-live': 'polite' });
  el.act = h('button', { type: 'button', onclick: toggleTake });
  el.note = h('div', { class: 'bpane-note' }, 'Waiting for the page…');
  el.root = h('aside', { class: 'bpane', hidden: true, 'aria-label': 'Browser' },
    h('div', { class: 'bpane-head' }, icon('globe'), el.who, el.act,
      h('button', { class: 'x', type: 'button', 'aria-label': 'Close the browser pane', title: 'Close', onclick: () => setOpen(false) }, icon('x'))),
    el.note, el.canvas);
  document.body.append(el.root);
  el.toggle = h('button', { id: 'strip-browser', class: 'strip-btn', type: 'button', hidden: true, 'aria-pressed': 'false',
    'aria-label': 'Browser', title: 'Browser: watch the hidden browser and take over', onclick: () => setOpen(!open) }, icon('globe'));
  const end = document.getElementById('tb-end');
  if (end) end.before(el.toggle); else document.body.append(el.toggle);

  el.canvas.addEventListener('click', (ev) => send(pointer('click', ev)));
  el.canvas.addEventListener('dblclick', (ev) => send(pointer('dblclick', ev)));
  el.canvas.addEventListener('contextmenu', (ev) => { ev.preventDefault(); send(pointer('click', ev, 'right')); });
  el.canvas.addEventListener('wheel', (ev) => { if (!taken()) return; ev.preventDefault(); send({ ...pointer('wheel', ev), dx: ev.deltaX, dy: ev.deltaY }); }, { passive: false });
  el.canvas.addEventListener('keydown', (ev) => {
    if (!taken()) return;
    ev.preventDefault();
    if (['Shift', 'Control', 'Alt', 'Meta'].includes(ev.key)) return;
    send({ kind: 'key', key: ev.key, code: ev.code, modifiers: mods(ev) });
  });

  on(['current', 'view', 'sessions', 'runstatus'], () => { check(); });
  setInterval(check, 1000);
}

const taken = () => !!(info && info.taken);
const mods = (ev) => (ev.altKey ? 1 : 0) | (ev.ctrlKey ? 2 : 0) | (ev.metaKey ? 4 : 0) | (ev.shiftKey ? 8 : 0);

function pointer(kind, ev, button = 'left') {
  const r = el.canvas.getBoundingClientRect();
  const x = Math.min(1, Math.max(0, (ev.clientX - r.left) / (r.width || 1)));
  const y = Math.min(1, Math.max(0, (ev.clientY - r.top) / (r.height || 1)));
  return { kind, x, y, button, modifiers: mods(ev) };
}

function send(event) {
  if (!taken() || !sid) return;
  if (event.kind !== 'key') el.canvas.focus({ preventScroll: true });
  post(`/api/sessions/${enc(sid)}/pane/input`, event).catch(() => {});
}

function liveShown() {
  const s = currentSession();
  if (!s || state.view !== 'run') return null;
  return isLive(runOf(s.id).status || s.status) ? s.id : null;
}

async function check() {
  if (busy) return;
  const id = liveShown();
  if (id !== sid) { stopFrames(); sid = id; info = null; if (!id) setOpen(false); }
  if (!id) { draw(); return; }
  busy = true;
  try { info = await get(`/api/sessions/${enc(id)}/pane`); } catch { info = null; }
  busy = false;
  if (!info || !info.available) { if (open && !taken()) setOpen(false); }
  draw();
  if (open && info?.available && !reader) startFrames();
}

function draw() {
  const can = !!(info && info.enabled && info.available);
  el.toggle.hidden = !can;
  el.toggle.classList.toggle('on', open);
  el.toggle.setAttribute('aria-pressed', String(open));
  el.root.classList.toggle('taken', taken());
  el.who.textContent = taken() ? 'You have the browser. The run waits.' : 'The run has the browser.';
  el.act.textContent = taken() ? 'Hand back' : 'Take over';
  el.act.classList.toggle('take', !taken());
  el.act.disabled = !can && !taken();
}

function setOpen(on) {
  open = on && !!sid;
  el.root.hidden = !open;
  if (!open) stopFrames();
  else if (info?.available) startFrames();
  draw();
}

async function toggleTake() {
  if (!sid) return;
  try {
    info = await post(`/api/sessions/${enc(sid)}/pane/${taken() ? 'give' : 'take'}`);
    if (taken()) el.canvas.focus({ preventScroll: true });
  } catch { /* the next check shows the state */ }
  draw();
}

function stopFrames() {
  if (reader) { reader.abort(); reader = null; }
}

async function startFrames() {
  stopFrames();
  const ctl = new AbortController();
  reader = ctl;
  const id = sid;
  try {
    const res = await fetchStream(`/api/sessions/${enc(id)}/pane/frames`, ctl.signal);
    if (!res.ok || !res.body) throw new Error('no stream');
    const dec = new TextDecoder();
    const rd = res.body.getReader();
    let buf = '';
    for (;;) {
      const { value, done } = await rd.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let cut;
      while ((cut = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, cut);
        buf = buf.slice(cut + 2);
        if (!block.startsWith('data: ')) continue;
        let m;
        try { m = JSON.parse(block.slice(6)); } catch { continue; }
        if (m.end) { ctl.abort(); break; }
        paint(m);
      }
    }
  } catch { /* aborted or gone */ }
  if (reader === ctl) reader = null;
}

async function paint(m) {
  if (typeof m.jpeg !== 'string' || !m.jpeg) return;
  try {
    const bytes = Uint8Array.from(atob(m.jpeg), (c) => c.charCodeAt(0));
    const bmp = await createImageBitmap(new Blob([bytes], { type: 'image/jpeg' }));
    if (bmp.width !== size.w || bmp.height !== size.h) {
      size = { w: bmp.width, h: bmp.height };
      el.canvas.width = bmp.width;
      el.canvas.height = bmp.height;
    }
    el.ctx.drawImage(bmp, 0, 0);
    bmp.close?.();
    if (el.note.isConnected) el.note.remove();
  } catch { /* a bad picture is skipped */ }
}

// --- shared with the research pane's Browser view (docs/designs/research-pane.md, section 4) ---

/** The session's frame stream: onFrame(m) per picture, onEnd() when it ends. Returns its AbortController. */
export function openFrames(id, onFrame, onEnd) {
  const ctl = new AbortController();
  (async () => {
    try {
      const res = await fetchStream(`/api/sessions/${enc(id)}/pane/frames`, ctl.signal);
      if (!res.ok || !res.body) throw new Error('no stream');
      const dec = new TextDecoder();
      const rd = res.body.getReader();
      let buf = '';
      for (;;) {
        const { value, done } = await rd.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let cut;
        while ((cut = buf.indexOf('\n\n')) >= 0) {
          const block = buf.slice(0, cut);
          buf = buf.slice(cut + 2);
          if (!block.startsWith('data: ')) continue;
          let m;
          try { m = JSON.parse(block.slice(6)); } catch { continue; }
          if (m.end) { ctl.abort(); break; }
          onFrame(m);
        }
      }
    } catch { /* aborted or gone */ }
    onEnd?.();
  })();
  return ctl;
}

/** Draw one frame on a canvas (pictures only, never the page's HTML). */
export async function paintTo(canvas, m) {
  if (typeof m.jpeg !== 'string' || !m.jpeg) return false;
  try {
    const bytes = Uint8Array.from(atob(m.jpeg), (c) => c.charCodeAt(0));
    const bmp = await createImageBitmap(new Blob([bytes], { type: 'image/jpeg' }));
    if (bmp.width !== canvas.width || bmp.height !== canvas.height) { canvas.width = bmp.width; canvas.height = bmp.height; }
    canvas.getContext('2d').drawImage(bmp, 0, 0);
    bmp.close?.();
    return true;
  } catch { return false; }
}

/** Clicks, double clicks, the wheel and keys on `canvas` as pane input events; `can()` says whether they go. */
export function bindInput(canvas, send, can) {
  const at = (kind, ev, button = 'left') => {
    const r = canvas.getBoundingClientRect();
    return { kind, x: Math.min(1, Math.max(0, (ev.clientX - r.left) / (r.width || 1))),
      y: Math.min(1, Math.max(0, (ev.clientY - r.top) / (r.height || 1))), button, modifiers: mods(ev) };
  };
  const go = (e) => { if (can()) { if (e.kind !== 'key') canvas.focus({ preventScroll: true }); send(e); } };
  canvas.addEventListener('click', (ev) => go(at('click', ev)));
  canvas.addEventListener('dblclick', (ev) => go(at('dblclick', ev)));
  canvas.addEventListener('contextmenu', (ev) => { if (!can()) return; ev.preventDefault(); go(at('click', ev, 'right')); });
  canvas.addEventListener('wheel', (ev) => { if (!can()) return; ev.preventDefault(); go({ ...at('wheel', ev), dx: ev.deltaX, dy: ev.deltaY }); }, { passive: false });
  canvas.addEventListener('keydown', (ev) => {
    if (!can()) return;
    ev.preventDefault();
    if (['Shift', 'Control', 'Alt', 'Meta'].includes(ev.key)) return;
    go({ kind: 'key', key: ev.key, code: ev.code, modifiers: mods(ev) });
  });
}
