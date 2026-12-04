// The browser pane's client side (docs/designs/browser-pane.md; app-v4.md, section 6a). The floating
// overlay is gone: the run's browser shows in the Screen module (views/screen.js) and in the
// Research module's Browser view (views/research.js). Both, and the capsule's thumbnail, draw from
// ONE frame stream per session, opened here (`watchFrames`): a second watcher shares the first one's
// request. Only pictures are drawn (a canvas, never the page's HTML).
import { enc, fetchStream } from '../api.js';

const mods = (ev) => (ev.altKey ? 1 : 0) | (ev.ctrlKey ? 2 : 0) | (ev.metaKey ? 4 : 0) | (ev.shiftKey ? 8 : 0);
export { mods as modifiers };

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

// --- one stream, every size (app-v4.md 6a: "One stream, three sizes") ---
//
// A frame is decoded once into an ImageBitmap and handed to every watcher, which draws it at its
// own size (the capsule's 28 x 18 thumbnail, the module, the stage, Research's Browser view).
// The newest frame is kept per session, so a watcher that arrives late, and the Screen module's
// "run ended" state, still have a picture.

const hub = { sid: null, ctl: null, watchers: new Set(), opened: 0 };
const lastBy = new Map();         // sid -> { bmp, w, h, seq, pointer, at }

/** Watch the session's pictures: `frame(f)` per decoded frame, `end()` when the stream ends.
 * Returns a function that stops watching; the stream closes when the last watcher leaves. */
export function watchFrames(sid, { frame, end } = {}) {
  if (hub.sid !== sid) closeHub();
  hub.sid = sid;
  const w = { frame, end };
  hub.watchers.add(w);
  const last = lastBy.get(sid);
  if (last && hub.ctl) frame?.(last);
  if (!hub.ctl) openHub(sid);
  return () => { hub.watchers.delete(w); if (!hub.watchers.size) closeHub(); };
}

/** The newest picture this window saw for a session (kept after its stream ended), or null. */
export const lastFrame = (sid) => lastBy.get(sid) || null;
/** Forget a session's kept picture (a new run in it, or its browser opened again). */
export function forgetFrame(sid) { const f = lastBy.get(sid); f?.bmp?.close?.(); lastBy.delete(sid); }
/** How many frame requests this window has opened (for the screenshots' check of "one request"). */
export const framesOpened = () => hub.opened;

function openHub(sid) {
  hub.opened += 1;
  let decoding = false, pending = null;
  const ctl = openFrames(sid, async (m) => {
    // Decode the newest only: a slow decode skips frames, never queues them.
    pending = m;
    if (decoding) return;
    decoding = true;
    while (pending) {
      const cur = pending; pending = null;
      const f = await decode(cur);
      if (!f || hub.ctl !== ctl) continue;
      const old = lastBy.get(sid);
      lastBy.set(sid, f);
      for (const w of [...hub.watchers]) { try { w.frame?.(f); } catch { /* a watcher's bug stays its own */ } }
      if (old && old.bmp !== f.bmp) old.bmp?.close?.();
    }
    decoding = false;
  }, () => {
    if (hub.ctl !== ctl) return;
    hub.ctl = null;
    const ws = [...hub.watchers];
    hub.watchers.clear();
    for (const w of ws) { try { w.end?.(); } catch { /* ignore */ } }
  });
  hub.ctl = ctl;
}

function closeHub() {
  const ctl = hub.ctl;
  hub.ctl = null;
  hub.watchers.clear();
  ctl?.abort();
}

async function decode(m) {
  if (typeof m.jpeg !== 'string' || !m.jpeg) return null;
  try {
    const bytes = Uint8Array.from(atob(m.jpeg), (c) => c.charCodeAt(0));
    const bmp = await createImageBitmap(new Blob([bytes], { type: 'image/jpeg' }));
    // The agent's pointer (live-view.md), when the stream carries one: fractions of the picture.
    const p = m.pointer && typeof m.pointer === 'object' && Number.isFinite(+m.pointer.x) && Number.isFinite(+m.pointer.y) ? {
      x: Math.min(1, Math.max(0, +m.pointer.x)), y: Math.min(1, Math.max(0, +m.pointer.y)),
      click: m.pointer.click ?? null, typing: !!m.pointer.typing } : null;
    return { bmp, w: bmp.width, h: bmp.height, seq: m.seq, pointer: p, at: performance.now() };
  } catch { return null; }
}

/** Draw a decoded frame on a canvas at the canvas's own pixel size (the thumbnail) or the picture's. */
export function drawFrame(canvas, f, { fit = false } = {}) {
  if (!canvas || !f?.bmp) return;
  try {
    if (fit) {
      // Fills the canvas without stretching: the top of the page, cropped at the sides or the foot.
      const ctx = canvas.getContext('2d');
      ctx.imageSmoothingQuality = 'high';
      const k = Math.max(canvas.width / f.w, canvas.height / f.h);
      const sw = canvas.width / k, sh = canvas.height / k;
      ctx.drawImage(f.bmp, (f.w - sw) / 2, 0, sw, sh, 0, 0, canvas.width, canvas.height);
      return;
    }
    if (canvas.width !== f.w || canvas.height !== f.h) { canvas.width = f.w; canvas.height = f.h; }
    canvas.getContext('2d').drawImage(f.bmp, 0, 0);
  } catch { /* a closed bitmap is skipped */ }
}

/** Draw one raw frame message on a canvas (kept for callers that read a stream of their own). */
export async function paintTo(canvas, m) {
  const f = await decode(m);
  if (!f) return false;
  drawFrame(canvas, f);
  f.bmp.close?.();
  return true;
}

/** Clicks, double clicks, the wheel and keys on `canvas` as pane input events; `can()` says whether they go.
 * `rect()` may give the picture's own rectangle inside the canvas (letterboxed); else the canvas's. */
export function bindInput(canvas, send, can, rect = null) {
  const at = (kind, ev, button = 'left') => {
    const r = rect?.() || canvas.getBoundingClientRect();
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
    // Ctrl+Alt+Pause is the app's hand-back key (app-v4.md 6a): it never goes to the page.
    if (isHandBack(ev)) return;
    ev.preventDefault();
    // Every key while taken goes to the tab, never to the app's own shortcuts (Esc, Ctrl+.).
    ev.stopPropagation();
    if (['Shift', 'Control', 'Alt', 'Meta'].includes(ev.key)) return;
    go({ kind: 'key', key: ev.key, code: ev.code, modifiers: mods(ev) });
  });
}

/** Ctrl+Alt+Pause (Windows reports Ctrl+Pause as the key "Cancel"; the code stays "Pause"). */
export const isHandBack = (ev) => ev.ctrlKey && ev.altKey && (ev.code === 'Pause' || ev.key === 'Pause' || ev.key === 'Cancel');
