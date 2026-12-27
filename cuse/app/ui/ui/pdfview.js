// A PDF in the document viewer (docs/designs/doc-viewer.md, "Renderers"), through pdf.js, which is
// vendored in vendor/pdfjs/ and loaded only when a PDF opens. The file is untrusted: pdf.js reads it
// in a worker of this page, nothing of it runs (no scripts, forms, XFA or attachments: only a page's
// picture, its text and its links are asked for), and a link leaves only by http, https or mailto.
// Nothing comes from the network: fonts, character maps and decoders are files beside pdf.js.

const PX = 96 / 72;                   // a PDF point in CSS pixels at 100%
const ZOOM = [0.25, 4];
const WIDEST = 1.5;                  // 'width' stops here: on a wide screen a page stays a page
const MOST_PIXELS = 25e6;             // of one page's picture (100 MB): beyond it, a little less sharp
const NEAR = 1, FAR = 3;              // in panel heights: drawn this close, freed beyond that
const SETTLE = 120;                   // ms without a change of size before the pages are drawn again
const LINK = new Set(['http:', 'https:', 'mailto:']);
const SAY = {
  PasswordException: 'This PDF is locked with a password, so it cannot be shown here.',
  InvalidPDFException: 'This PDF is damaged and cannot be opened.',
  reader: 'The PDF reader did not load. Close the file and open it again.',
};

// The page may be / or /classic/, bundled or not: always beside the page, never beside this script.
const beside = (path) => new URL(path, document.baseURI).href;
let reader = null, sheet = null;
const seats = new WeakMap();          // a box -> what it shows and what is still opening in it

function el(tag, cls, attrs = {}) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}

function loadReader() {
  const src = beside('vendor/pdfjs/pdf.min.mjs');
  reader ||= import(src).then((lib) => { lib.GlobalWorkerOptions.workerSrc = beside('vendor/pdfjs/pdf.worker.min.mjs'); return lib; });
  reader.catch(() => { reader = null; });
  return reader;
}

/** pdf.css, unless the page has it already. */
function loadSheet() {
  if (!sheet && document.querySelector('link[rel="stylesheet"][href$="pdf.css"]')) return Promise.resolve();
  sheet ||= new Promise((done) => {
    const link = el('link', '', { rel: 'stylesheet', href: beside('pdf.css') });
    link.onload = link.onerror = done;
    document.head.append(link);
  });
  return sheet;
}

/**
 * Shows a PDF in `box`. bytes: an ArrayBuffer or a typed array; it stays the caller's.
 * onPage(n, pages) when another page is in sight (and once at the start); onError(sentence) when it
 * cannot be shown. `at` is a place() to start from (the same file read again). A PDF shown in the same
 * box stays until the new one is ready. Resolves to the view, or to null: after onError, or when the
 * box went on to something else (another openPdf, or its content replaced) before this one was ready.
 */
export async function openPdf(box, bytes, { onPage = () => {}, onError = () => {}, at = null } = {}) {
  const seat = seats.get(box) || { opening: null, view: null };
  seats.set(box, seat);
  seat.opening?.();
  const root = el('div', 'pdfv', { tabindex: '0', role: 'group' });
  root.hidden = true;
  box.append(root);                   // its place in the box: when that is gone, nobody waits for it
  let task = null, off = false;
  const stop = () => { off = true; root.remove(); task?.destroy().catch(() => {}); };
  seat.opening = stop;
  const gone = () => off || root.parentNode !== box;
  const fail = (e, why) => {
    const told = !gone();
    if (seat.opening === stop) seat.opening = null;
    stop();
    if (told) { console.warn('PDF:', e?.name, e?.message); onError(why || SAY[e?.name] || SAY.InvalidPDFException); }
    return null;
  };

  let lib;
  try { [lib] = await Promise.all([loadReader(), loadSheet()]); } catch (e) { return fail(e, SAY.reader); }
  if (gone()) return fail();
  try {
    task = lib.getDocument({
      data: new Uint8Array(bytes).slice(),      // pdf.js gives the bytes away to its worker
      cMapUrl: beside('vendor/pdfjs/cmaps/'), standardFontDataUrl: beside('vendor/pdfjs/standard_fonts/'), wasmUrl: beside('vendor/pdfjs/wasm/'),
      enableXfa: false, verbosity: lib.VerbosityLevel.ERRORS,
    });
    const pdf = await task.promise, first = await pdf.getPage(1);
    if (gone()) return fail();
    seat.opening = null;
    root.hidden = false;
    seat.view?.destroy();
    const view = show({ lib, pdf, first, root, box, onPage, at, close: () => { if (seat.view === view) seat.view = null; stop(); } });
    seat.view = view;
    view.start();
    return view;
  } catch (e) { return fail(e); }
}

/** What scrolls the pages: the box or what it sits in, or, when nothing there does, the pages' own root. */
function scrollerOf(box, root) {
  for (let n = box; n && n !== document.body; n = n.parentElement) {
    const y = getComputedStyle(n).overflowY;
    if (y === 'auto' || y === 'scroll') return n;
    if (y !== 'visible') break;
  }
  root.classList.add('own');
  return root;
}

function show({ lib, pdf, first, root, box, onPage, at, close }) {
  const life = new AbortController(), { signal } = life;
  const scroller = scrollerOf(box, root), count = pdf.numPages;
  const size = first.getViewport({ scale: 1 });
  const pages = Array.from({ length: count }, (_, i) => ({ n: i + 1, w: size.width, h: size.height, pdf: i ? null : first,
    el: el('div', 'pdfv-page', { 'data-page': i + 1, role: 'group', 'aria-label': `Page ${i + 1} of ${count}` }),
    top: 0, wide: 0, high: 0, canvas: null, drawn: 0, failed: false, layer: null, divs: [], links: null, marks: null, text: null }));
  root.setAttribute('aria-label', `PDF, ${count} ${count === 1 ? 'page' : 'pages'}`);
  root.append(...pages.map((p) => p.el));

  let zoom = 'width', avail = 0, tall = 0, gap = 0, pad = 0;
  let current = 0, place = at ? { ...at } : { page: 1, part: -1 }, pinned = null;
  let busy = null, settle = 0, frame = 0, dead = false;
  let hits = [], hit = -1, reveal = false, looking = null;

  // ---- sizes and the place ----

  const scaleOf = (p) => (zoom === 'width' ? Math.min(avail / p.w, WIDEST * PX) : zoom * PX);
  const originY = () => (scroller === root ? 0 : root.getBoundingClientRect().top - scroller.getBoundingClientRect().top - scroller.clientTop + scroller.scrollTop);
  const seen = () => !dead && avail > 0;

  /** Did the room for the pages change? Nothing is kept of a closed panel: the place waits for it. */
  function measure() {
    const cs = getComputedStyle(root);
    pad = parseFloat(cs.paddingTop) || 0; gap = parseFloat(cs.rowGap) || 0;
    const wide = root.clientWidth - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0);
    if (wide <= 0) { avail = 0; return false; }
    const changed = wide !== avail || scroller.clientHeight !== tall;
    avail = wide; tall = scroller.clientHeight;
    return changed;
  }

  /** Gives every page its size, and puts the place that was at the top of the panel back there (part -1 of
   * page 1 is above it: the very top, with the margin). */
  function layout() {
    if (!seen()) return;
    const middle = scroller.scrollWidth > scroller.clientWidth ? (scroller.scrollLeft + scroller.clientWidth / 2) / scroller.scrollWidth : 0.5;
    let y = pad;
    for (const p of pages) {
      const s = scaleOf(p), wide = Math.max(1, Math.floor(p.w * s + 0.01)), high = Math.max(1, Math.round(p.h * s));
      if (wide !== p.wide || high !== p.high) {
        p.wide = wide; p.high = high;
        p.el.style.width = `${wide}px`; p.el.style.height = `${high}px`;
        p.el.style.setProperty('--total-scale-factor', wide / p.w);
      }
      p.top = y; y += high + gap;
    }
    const p = pages[place.page - 1] || pages[0];
    scroller.scrollTop = originY() + p.top + place.part * p.high;
    scroller.scrollLeft = middle * scroller.scrollWidth - scroller.clientWidth / 2;
    update();
  }

  /** The page at a height of the pages' column (the one above it, in a gap). */
  function pageAt(y) {
    let lo = 0, hi = count - 1;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (pages[mid].top <= y) lo = mid; else hi = mid - 1; }
    return pages[lo];
  }

  function update() {
    if (!seen() || !scroller.clientHeight) return;
    const top = scroller.scrollTop, y = top - originY(), p = pageAt(y);
    place = { page: p.n, part: (y - p.top) / p.high };
    if (pinned && Math.abs(pinned.top - top) > 2) pinned = null;
    const atEnd = top > 0 && top + scroller.clientHeight >= scroller.scrollHeight - 2;
    const now = pinned ? pinned.page : atEnd ? count : pageAt(y + tall / 3).n;
    if (now !== current) { current = now; onPage(now, count); }
    pump();
  }

  function goTo(n) {
    const p = pages[Math.min(count, Math.max(1, Math.round(n) || 1)) - 1];
    if (!seen()) { place = { page: p.n, part: p.n === 1 ? -1 : 0 }; return; }
    scroller.scrollTop = originY() + (p.n === 1 ? 0 : p.top - gap / 2);
    pinned = { page: p.n, top: scroller.scrollTop };
    update();
  }

  // ---- drawing: one page at a time, what is in sight first ----

  const distance = (p, y) => Math.max(0, p.top - (y + tall), y - (p.top + p.high));
  /** How wide a page's picture is to be: the screen's own pixels, up to the most one page may take. */
  function pixels(p) {
    const r = devicePixelRatio || 1;
    return Math.max(1, Math.round(p.wide * r * Math.min(1, Math.sqrt(MOST_PIXELS / (p.wide * p.high * r * r)))));
  }

  function pump() {
    if (!seen()) return;
    const y = scroller.scrollTop - originY();
    for (const p of pages) if ((p.layer || p.canvas) && distance(p, y) > FAR * tall) free(p);
    if (busy) { if (distance(busy.page, y) > FAR * tall) busy.stop(); return; }
    let best = null, near = NEAR * tall + 1;
    for (let i = pageAt(y - NEAR * tall).n - 1; i < count && pages[i].top < y + tall + near; i++) {
      const p = pages[i], d = distance(p, y);
      if (p.failed || p.drawn === pixels(p)) continue;
      if (p.canvas && settle) continue;           // still being resized: the old picture stretches
      if (d < near) { best = p; near = d; }
    }
    if (best) draw(best);
  }

  async function draw(p) {
    let stopped = false, render = null;
    const mine = { page: p, stop: () => { stopped = true; render?.cancel(); } };
    busy = mine;
    try {
      p.pdf ||= await pdf.getPage(p.n);
      if (stopped) return;
      const wide = pixels(p), canvas = el('canvas', 'pdfv-canvas', { 'aria-hidden': 'true' });
      canvas.width = wide; canvas.height = Math.max(1, Math.round(p.high * wide / p.wide));
      render = p.pdf.render({ canvas, viewport: p.pdf.getViewport({ scale: wide / p.w }), annotationMode: lib.AnnotationMode.ENABLE });
      await render.promise;
      if (stopped) { canvas.width = canvas.height = 0; return; }
      drop(p);
      p.canvas = canvas; p.drawn = wide;
      p.el.prepend(canvas);
      if (!p.layer) await addText(p, () => stopped);
    } catch (e) {
      if (stopped || dead || e?.name === 'RenderingCancelledException') return;
      console.warn('PDF: page', p.n, e?.message);
      p.failed = true;
      if (!p.canvas) { const why = el('p', 'pdfv-why'); why.textContent = 'This page is damaged and cannot be drawn.'; p.el.append(why); }
    } finally {
      if (busy === mine) busy = null;
      if (!dead) pump();
    }
  }

  function drop(p) {
    if (!p.canvas) return;
    p.canvas.width = p.canvas.height = 0;        // gives its memory back now, not at the next collection
    p.canvas.remove();
    p.canvas = null; p.drawn = 0;
  }

  function free(p) {
    drop(p);
    const s = document.getSelection();
    if (p.layer && !(s && !s.isCollapsed && s.containsNode(p.el, true))) {       // a selection keeps its words
      p.layer.remove(); p.links?.remove(); p.marks?.remove();
      p.layer = p.links = p.marks = null; p.divs = [];
    }
    if (busy?.page !== p) p.pdf?.cleanup();
  }

  // ---- text and links ----

  /** A page's text as pdf.js gives it, and once more folded for the search, letter for letter. */
  function textOf(p) {
    if (p.text) return p.text;
    const job = (async () => {
      p.pdf ||= await pdf.getPage(p.n);
      const content = await p.pdf.getTextContent({ includeMarkedContent: true });
      const starts = [], parts = [];
      let from = 0;
      for (const item of content.items) {
        if (item.str === undefined) continue;
        const s = foldText(item.str) + (item.hasEOL ? ' ' : '');
        starts.push(from); parts.push(s); from += s.length;
      }
      return { content, starts, folded: parts.join('') };
    })();
    p.text = job;
    job.catch(() => { p.text = null; });
    return job;
  }

  async function addText(p, stopped) {
    const [{ content }, notes] = await Promise.all([textOf(p), p.pdf.getAnnotations({ intent: 'display' }).catch(() => [])]);
    if (stopped() || dead) return;
    const layer = el('div', 'pdfv-text'), viewport = p.pdf.getViewport({ scale: 1 });
    const text = new lib.TextLayer({ textContentSource: content, container: layer, viewport });
    await text.render();
    if (stopped() || dead) return;
    // The empty part of the page belongs to this while a selection is drawn, so that it does not jump.
    layer.append(el('div', 'pdfv-end'));
    layer.addEventListener('selectstart', () => layer.classList.add('selecting'));
    layer.addEventListener('mousedown', fromBlank);
    p.layer = layer; p.divs = text.textDivs;
    p.links = el('div', 'pdfv-links');
    p.el.append(layer, p.links);
    for (const a of notes) if (a.subtype === 'Link' && a.url) addLink(p, a, viewport);
    mark(p);
  }

  function addLink(p, note, viewport) {
    let url;
    try { url = new URL(note.url); } catch { return; }
    if (!LINK.has(url.protocol)) return;
    const [x1, y1] = viewport.convertToViewportPoint(note.rect[0], note.rect[1]), [x2, y2] = viewport.convertToViewportPoint(note.rect[2], note.rect[3]);
    const a = el('a', 'pdfv-link', { href: url.href, target: '_blank', rel: 'noopener noreferrer', title: url.href, 'aria-label': `Link to ${url.href}` });
    put(a, Math.min(x1, x2) / p.w, Math.min(y1, y2) / p.h, Math.abs(x2 - x1) / p.w, Math.abs(y2 - y1) / p.h);
    p.links.append(a);
  }

  function put(node, x, y, w, h) {
    Object.assign(node.style, { left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` });
  }

  /** The place in the words nearest to a point of the window: [text node, offset], or null. */
  function wordsAt(x, y) {
    const p = pageAt(y - root.getBoundingClientRect().top + (scroller === root ? root.scrollTop : 0));
    let best = null, off = Infinity, side = Infinity;
    for (const d of p.divs) {
      if (!d.firstChild) continue;
      const r = d.getBoundingClientRect(), dy = Math.max(0, r.top - y, y - r.bottom), dx = Math.max(0, r.left - x, x - r.right);
      if (r.width && (dy < off - 1 || (dy <= off + 1 && dx < side))) { best = { node: d.firstChild, r }; off = dy; side = dx; }
    }
    if (!best) return null;
    const { node, r } = best, inside = (v, a, b) => Math.min(b - 0.5, Math.max(a + 0.5, v));
    const at = document.caretPositionFromPoint?.(inside(x, r.left, r.right), inside(y, r.top, r.bottom));
    return at?.offsetNode === node ? [node, at.offset] : [node, x > r.right ? node.length : 0];
  }

  /** A selection that starts beside the words, as at the left of a line. The browser would start it at
   * the end of the page, since each word lies on its own; so it is drawn here, from the nearest word. */
  function fromBlank(ev) {
    if (ev.button || ev.shiftKey || ev.detail > 1 || ev.target.closest('.pdfv-text span')) return;
    const start = wordsAt(ev.clientX, ev.clientY), drag = new AbortController();
    ev.preventDefault();
    root.focus({ preventScroll: true });
    document.getSelection().removeAllRanges();
    if (!start) return;
    document.addEventListener('mousemove', (to) => {
      if (!(to.buttons & 1)) { drag.abort(); return; }
      const end = wordsAt(to.clientX, to.clientY);
      if (end && start[0].isConnected) document.getSelection().setBaseAndExtent(...start, ...end);
    }, { signal: AbortSignal.any([signal, drag.signal]) });
    document.addEventListener('mouseup', () => drag.abort(), { signal: drag.signal });
  }

  const letGo = () => root.querySelectorAll('.pdfv-text.selecting').forEach((n) => n.classList.remove('selecting'));
  document.addEventListener('pointerup', letGo, { signal });
  document.addEventListener('pointercancel', letGo, { signal });

  // ---- find ----

  const firstHit = (n) => { let lo = 0, hi = hits.length; while (lo < hi) { const mid = (lo + hi) >> 1; if (hits[mid].page < n) lo = mid + 1; else hi = mid; } return lo; };

  /** The marks of a page: boxes over its words, in parts of the page, so they grow with it. */
  function mark(p) {
    p.marks?.remove(); p.marks = null;
    let i = firstHit(p.n);
    if (!p.layer || hits[i]?.page !== p.n) return;
    const marks = el('div', 'pdfv-marks', { 'aria-hidden': 'true' }), page = p.el.getBoundingClientRect(), { starts } = hits[i];
    const range = document.createRange();
    for (; hits[i]?.page === p.n; i++) {
      const { from, to } = hits[i];
      for (let k = lastUpTo(starts, from); k < starts.length && starts[k] < to; k++) {
        const node = p.divs[k]?.firstChild;
        if (!node) continue;
        const a = Math.max(0, from - starts[k]), b = Math.min(node.length, to - starts[k]);
        if (a >= b) continue;
        range.setStart(node, a); range.setEnd(node, b);
        for (const r of range.getClientRects()) {
          if (!r.width) continue;
          const m = el('i', i === hit ? 'pdfv-mark on' : 'pdfv-mark', { 'data-hit': i });
          put(m, (r.left - page.left) / page.width, (r.top - page.top) / page.height, r.width / page.width, r.height / page.height);
          marks.append(m);
        }
      }
    }
    p.marks = marks;
    p.el.insertBefore(marks, p.layer);
    if (reveal && hits[hit]?.page === p.n) toHit();
  }

  /** Brings the current hit into sight: its page first, and the words themselves once they are there. */
  function toHit() {
    const h = hits[hit];
    if (!h || !seen()) return;
    const p = pages[h.page - 1];
    if (!p.layer) {
      reveal = true;
      if (distance(p, scroller.scrollTop - originY()) > 0) goTo(p.n); else pump();
      return;
    }
    reveal = false;
    const m = p.marks?.querySelector('.on');
    if (!m) { goTo(p.n); return; }
    const a = m.getBoundingClientRect(), b = scroller.getBoundingClientRect(), room = Math.min(48, tall / 4);
    if (a.top < b.top + room || a.bottom > b.top + tall - room) scroller.scrollTop += a.top - b.top - tall / 3;
    if (a.left < b.left || a.right > b.left + scroller.clientWidth) scroller.scrollLeft += a.left - b.left - scroller.clientWidth / 3;
    pinned = { page: h.page, top: scroller.scrollTop };        // the page of the hit is the one being read
    update();
  }

  function choose(n) {
    if (!hits.length) return 0;
    root.querySelectorAll('.pdfv-mark.on').forEach((m) => m.classList.remove('on'));
    hit = (n + hits.length) % hits.length;
    root.querySelectorAll(`.pdfv-mark[data-hit="${hit}"]`).forEach((m) => m.classList.add('on'));
    toHit();
    return hit + 1;
  }

  /** Every place of some words, whatever their case. A later find overtakes an earlier one, which then
   * resolves to the later one's count. */
  function find(text) {
    const words = foldText(String(text ?? '')).trim().replace(/ +/g, ' ');
    const turn = looking = {};
    return turn.job = (async () => {
      const found = [];
      if (words) {
        const re = new RegExp(words.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/ /g, ' +'), 'g');
        for (const p of pages) {
          const t = await textOf(p).catch(() => null);         // a damaged page has no words
          if (dead) return 0;
          if (looking !== turn) return looking.job;
          for (const m of t?.folded.matchAll(re) || []) found.push({ page: p.n, from: m.index, to: m.index + m[0].length, starts: t.starts });
        }
      }
      hits = found; hit = -1; reveal = false;
      for (const p of pages) if (p.layer) mark(p);
      if (hits.length) choose(firstHit(current) % hits.length);
      return hits.length;
    })();
  }

  // ---- life ----

  /** The other pages' own sizes, a few at a time; the place in sight stays where it is. */
  async function sizes() {
    for (let i = 1; i < count && !dead; i += 64) {
      let changed = false;
      await Promise.all(pages.slice(i, i + 64).map(async (p) => {
        try { p.pdf ||= await pdf.getPage(p.n); } catch { return; }
        const v = p.pdf.getViewport({ scale: 1 });
        if (Math.abs(v.width - p.w) > 0.01 || Math.abs(v.height - p.h) > 0.01) { p.w = v.width; p.h = v.height; p.wide = 0; changed = true; }
      }));
      if (changed && !dead) layout();
    }
  }

  function resized() {
    if (dead) return;
    const was = avail;
    if (!measure() && was) { pump(); return; }
    clearTimeout(settle);
    settle = setTimeout(() => { settle = 0; pump(); }, SETTLE);
    layout();
  }
  const watch = new ResizeObserver(resized);

  return {
    pages: count,
    page: () => current || 1,
    goTo,
    /** The factor the page in sight is drawn at (1 is its real size); fits() says whether it follows the panel. */
    zoom: () => (zoom === 'width' ? (seen() ? scaleOf(pages[(current || 1) - 1]) / PX : 1) : zoom),
    fits: () => zoom === 'width',
    setZoom(z) {
      zoom = z === 'width' ? z : Math.min(ZOOM[1], Math.max(ZOOM[0], Number(z) || 1));
      layout();
    },
    find,
    next: () => choose(hit + 1),
    prev: () => choose(hit - 1),
    hit: () => hit + 1,
    pageOf(node) {
      const p = (node?.nodeType === 1 ? node : node?.parentElement)?.closest('.pdfv-page');
      return p && root.contains(p) ? Number(p.dataset.page) : 0;
    },
    place: () => ({ ...place }),
    destroy() {
      if (dead) return;
      dead = true;
      life.abort(); watch.disconnect(); clearTimeout(settle); cancelAnimationFrame(frame);
      busy?.stop();
      pages.forEach(drop);
      close();
    },
    start() {
      measure();
      layout();
      watch.observe(root);
      if (scroller !== root) watch.observe(scroller);
      addEventListener('resize', resized, { signal });          // another screen, another device scale
      scroller.addEventListener('scroll', () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(update); }, { signal, passive: true });
      sizes();
    },
  };
}

/** Lower case, plain quotes and plain spaces, and never another length: a place stays a place. */
function foldText(s) {
  const low = s.toLowerCase();
  const same = low.length === s.length ? low : Array.from(s, (c) => (c.toLowerCase().length === c.length ? c.toLowerCase() : c)).join('');
  return same.replace(/\s/g, ' ').replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"');
}

/** The last index of a sorted list whose value is at most x. */
function lastUpTo(sorted, x) {
  let lo = 0, hi = sorted.length - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (sorted[mid] <= x) lo = mid; else hi = mid - 1; }
  return lo;
}
