// Floating layers (menus, listboxes, tooltips): placed against an anchor, flipped to the side
// with room and shifted so they never clip at a window edge (docs/designs/app-v3.md, Micro UI).
const GAP = 4, EDGE = 8;

/** The app's zoom (Ctrl + and -). Rects come back zoomed; lengths written to style are zoomed again. */
export const zoomOf = () => parseFloat(document.documentElement.style.zoom) || 1;

/**
 * Place `pop` (position: fixed) against `anchor`. side: 'bottom' | 'top' | 'right';
 * align: 'start' | 'end' | 'center'. A layer taller than the room left scrolls inside.
 */
export function place(pop, anchor, { side = 'bottom', align = 'start', match = false } = {}) {
  const a = anchor.getBoundingClientRect();
  const vw = innerWidth, vh = innerHeight;
  const z = zoomOf();
  pop.style.maxHeight = '';
  if (match) pop.style.minWidth = `${Math.round(a.width / z)}px`;
  let r = pop.getBoundingClientRect();
  let x, y, s = side;
  if (side === 'right') {
    x = a.right + GAP; y = a.top;
    if (x + r.width > vw - EDGE) { x = a.left - GAP - r.width; s = 'left'; }
  } else {
    const below = vh - a.bottom - GAP - EDGE, above = a.top - GAP - EDGE;
    s = side === 'top' ? (r.height <= above || above > below ? 'top' : 'bottom') : (r.height <= below || below >= above ? 'bottom' : 'top');
    const room = s === 'bottom' ? below : above;
    if (r.height > room) { pop.style.maxHeight = `${Math.max(120, room) / z}px`; r = pop.getBoundingClientRect(); }
    y = s === 'bottom' ? a.bottom + GAP : a.top - GAP - r.height;
    x = align === 'end' ? a.right - r.width : align === 'center' ? a.left + (a.width - r.width) / 2 : a.left;
  }
  x = Math.min(Math.max(EDGE, x), vw - EDGE - r.width);
  y = Math.min(Math.max(EDGE, y), vh - EDGE - r.height);
  pop.style.left = `${Math.round(x / z)}px`;
  pop.style.top = `${Math.round(y / z)}px`;
  pop.dataset.side = s;
}

/** Where floating layers live: above the app and above a sheet's scrim. */
export function layer() {
  let l = document.getElementById('pops');
  if (!l) { l = document.createElement('div'); l.id = 'pops'; document.body.append(l); }
  return l;
}

/** Calls `fn` once on a press outside every given element, a resize, or a scroll outside the layer. */
export function onOutside(els, fn) {
  const inside = (t) => els.some((e) => e && e.contains(t));
  const down = (ev) => { if (!inside(ev.target)) fn(); };
  const scroll = (ev) => { if (!inside(ev.target)) fn(); };
  const resize = () => fn();
  document.addEventListener('pointerdown', down, true);
  document.addEventListener('scroll', scroll, true);
  addEventListener('resize', resize);
  return () => {
    document.removeEventListener('pointerdown', down, true);
    document.removeEventListener('scroll', scroll, true);
    removeEventListener('resize', resize);
  };
}

/** Type-ahead: letters typed within 600 ms pick the next item whose text starts with them. */
export function typeahead() {
  let buf = '', t = 0;
  return (key, items, from, text = (x) => x.textContent) => {
    if (key.length !== 1 || !/\S/.test(key)) return -1;
    const now = performance.now();
    buf = now - t > 600 ? key.toLowerCase() : buf + key.toLowerCase();
    t = now;
    const n = items.length;
    const start = buf.length === 1 ? from + 1 : from;
    for (let k = 0; k < n; k++) {
      const i = (start + k + n) % n;
      if (text(items[i]).trim().toLowerCase().startsWith(buf)) return i;
    }
    return -1;
  };
}

/** Pretty keys: "Ctrl+Shift+H" -> ["Ctrl", "Shift", "H"]. */
export function keyChips(combo) {
  const frag = document.createDocumentFragment();
  String(combo).split(/\s+/).forEach((chord, ci) => {
    if (ci) frag.append(document.createTextNode(' '));
    chord.split('+').filter(Boolean).forEach((k) => {
      const kbd = document.createElement('kbd');
      kbd.textContent = k;
      frag.append(kbd);
    });
  });
  return frag;
}
