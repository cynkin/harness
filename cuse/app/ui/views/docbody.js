// The document viewer's renderers (docs/designs/doc-viewer.md): one file of a run, drawn by its kind.
// The Document module (views/doc.js) and the old look's drawer (views/sheets.js) both use drawDoc.
// A document is untrusted: its text goes in as text nodes, links are http, https and mailto only,
// and a picture shows only when the server sent it as a data URL.
import { h, clear, basename, button } from '../dom.js';
import { icon } from '../icons.js';
import { get, enc, fetchStream } from '../api.js';
import { md } from '../ui/markdown.js';
import { highlight, langOf, langOfFence } from '../ui/highlight.js';
import { segmented } from '../ui/segmented.js';
import { createSelect } from '../ui/select.js';

const CHUNK = 100;              // lines drawn at a time
const ROWS = 60;                // sheet rows drawn at a time
const LONG_LINE = 2000;         // a longer line is not coloured, and turns wrapping on
const COLOUR_NOW = 60000;       // up to this many characters are coloured before the first paint
const MOST_FOUND = 9999;
const PROSE = /\.(txt|log|md|markdown|mdx|rst|text)$/i;
const MARKDOWN = /\.(md|markdown|mdx)$/i;
const SAFE_LINK = /^(https?:|mailto:)/i;

export const sizeOf = (n) => (n == null ? '' : n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`);
const plural = (n, word) => `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;
const turns = new WeakMap();    // box -> the drawing that owns it: a late answer for another one is dropped

/**
 * Reads the file and draws it into `box`. Returns its controller, or null when the file could not be
 * shown or another drawing took the box meanwhile.
 * opts: source, wrap, sheet (how it was left) · was (the controller it replaces: no skeleton, and
 * nothing is redrawn when the file is the same) · tools (false: the caller has a bar of its own) ·
 * scroller (what scrolls, when it is not the view) · onPath, onPage(n), onChange(), onReady(ctl),
 * onFail() · folder() (opens the file's folder).
 */
export async function drawDoc(box, sid, path, opts = {}) {
  const mine = {}, was = opts.was || null, name = basename(path);
  const still = () => turns.get(box) === mine;
  turns.set(box, mine);
  box.classList.add('dv-box');
  box.setAttribute('aria-busy', 'true');
  if (!was) clear(box, loading());
  const url = `/api/sessions/${enc(sid)}/file?path=${enc(path)}&view=1`;
  try {
    const file = await get(url);
    if (!still()) return null;
    const kind = Object.hasOwn(KINDS, file.kind || '') ? file.kind : file.image ? 'image' : 'text';
    if (was && kind !== 'pdf' && sameFile(was.file, file)) { box.removeAttribute('aria-busy'); return was; }
    let bytes = null;
    if (kind === 'pdf') { bytes = await rawBytes(`${url}&raw=1`); if (!still()) return null; }
    const place = was?.place?.();
    if (!(kind === 'pdf' && was?.pdf)) was?.destroy();
    const ctl = await KINDS[kind]({ box, file, name, bytes, still, opts });
    if (!still()) { ctl?.destroy(); return null; }
    Object.assign(ctl, { kind, file, name });
    box.removeAttribute('aria-busy');
    if (place) ctl.restore?.(place);
    opts.onReady?.(ctl);
    return ctl;
  } catch (e) {
    if (!still()) return null;
    was?.destroy();
    box.removeAttribute('aria-busy');
    clear(box, trouble(e, () => drawDoc(box, sid, path, { ...opts, was: null }), opts));
    opts.onFail?.(e);
    return null;
  }
}

/** Nothing that comes in later may draw into this box. */
export function dropDoc(box) { turns.delete(box); }

const inner = (f) => JSON.stringify(f.blocks || f.sheets || f.why || '');
const sameFile = (a, b) => !!a && a.kind === b.kind && a.size === b.size && a.content === b.content && inner(a) === inner(b);

async function rawBytes(url) {
  const res = await fetchStream(url);
  if (!res.ok) {
    let words = '';
    try { words = (await res.json()).error; } catch { /* no words with it */ }
    throw Object.assign(new Error(words || 'The file could not be read.'), { status: res.status });
  }
  return new Uint8Array(await res.arrayBuffer());
}

// --- the states around a document ---

function loading() {
  return h('div', { class: 'dv-wait', role: 'status', 'aria-label': 'Loading the document' }, [62, 88, 94, 71, 0, 90, 84, 46].map((w) => h('i', { class: 'sk-line', style: `width:${w}%` })));
}

function trouble(e, retry, opts) {
  const s = e?.status;
  const [head, next] = s === 404 ? ['This file is not there any more.', 'It was moved, renamed or deleted after the run wrote it.']
    : s === 403 ? ['This file is not shown here.', e.message]
      : s === 413 ? ['This file is too big to show here.', 'Open it from its folder instead.']
        : s === 0 ? ['The file could not be read.', 'The app lost its local server for a moment.'] : ['The file could not be shown.', 'Try again, or open it from its folder.'];
  return h('div', { class: 'dv-state', role: 'alert' }, icon('alert'), h('p', { class: 'dv-state-h' }, head), h('p', { class: 'dv-state-p' }, next),
    h('div', { class: 'dv-state-acts' }, s === 403 || s === 413 ? null : button('Try again', retry), opts.folder && s !== 403 ? button('Show in folder', opts.folder, { kind: 'quiet' }) : null),
    e?.message && s !== 403 ? h('p', { class: 'dv-state-raw' }, e.message) : null);
}

const nothing = (words) => h('p', { class: 'dv-none' }, words);
const cutNote = (words, opts) => h('div', { class: 'dv-cut', role: 'note' }, h('span', null, words),
  opts.folder ? h('button', { class: 'link', type: 'button', onclick: opts.folder }, 'Show in folder') : null);
const cutWords = (file) => `The file goes on: only the first ${sizeOf(new Blob([file.content]).size)} of ${sizeOf(file.size)} is shown.`;

/** The part that scrolls: one Tab stop, so the arrow and page keys scroll it. */
const viewOf = (cls, name, ...kids) => h('div', { class: `dv-view ${cls}`, tabindex: '0', role: 'region', 'aria-label': name }, kids);

const keepTop = (view, opts) => {
  const s = opts.scroller || view;
  return {
    place: () => ({ top: s.scrollTop, left: view.scrollLeft, part: s.scrollTop / Math.max(1, s.scrollHeight - s.clientHeight) }),
    restore: (p) => { s.scrollTop = p.top; view.scrollLeft = p.left; },
  };
};

// --- marks for what Find found: painted by the browser over the text, which stays as it is ---

const HL = () => (globalThis.CSS?.highlights && globalThis.Highlight ? CSS.highlights : null);
function paintFound(ranges, at) {
  const reg = HL();
  if (!reg) { if (at) { const s = getSelection(); s.removeAllRanges(); s.addRange(at); } return; }
  reg.set('dv-found', new Highlight(...ranges));
  if (at) { const one = new Highlight(at); one.priority = 1; reg.set('dv-at', one); } else reg.delete('dv-at');
}
export function clearFound() { const reg = HL(); reg?.delete('dv-found'); reg?.delete('dv-at'); }

/** Scrolls so `rect` is in sight, a third down the view when it was not. */
function reveal(view, scroller, rect) {
  const v = scroller.getBoundingClientRect(), z = v.width / (scroller.offsetWidth || 1) || 1;
  if (rect.top < v.top + 30 || rect.bottom > v.bottom - 24) scroller.scrollTop += (rect.top - v.top - v.height / 3) / z;
  const w = view.getBoundingClientRect();
  if (rect.left < w.left + 72 || rect.right > w.right - 16) view.scrollLeft += (rect.left - w.left - w.width / 3) / z;
}

/** Find in text the page already holds (Markdown, Word): matches run over bold, links and code. */
function textFinder(root, view, scroller) {
  let hits = [], at = -1;
  const BLOCK = /^(P|LI|H[1-6]|TD|TH|PRE|DIV|BLOCKQUOTE|UL|OL|TABLE)$/;
  function show() { paintFound(hits, hits[at]); reveal(view, scroller, hits[at].getBoundingClientRect()); }
  function find(q) {
    hits = []; at = -1; clearFound();
    q = q.toLowerCase();
    if (!q) return 0;
    const nodes = [], starts = [];
    let all = '', last = null;
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) {
      let b = n.parentElement;
      while (b && b !== root && !BLOCK.test(b.tagName)) b = b.parentElement;
      if (last && b !== last) all += '\n';
      last = b; starts.push(all.length); nodes.push(n);
      const low = n.data.toLowerCase();
      all += low.length === n.data.length ? low : n.data;
    }
    // The text node that holds place i; an end belongs to the node it closes.
    const spot = (i, end) => {
      let lo = 0, hi = starts.length - 1;
      while (lo < hi) { const m = (lo + hi + 1) >> 1; if (starts[m] < i || (!end && starts[m] === i)) lo = m; else hi = m - 1; }
      return [nodes[lo], Math.min(i - starts[lo], nodes[lo].data.length)];
    };
    for (let i = all.indexOf(q); i >= 0 && hits.length < MOST_FOUND; i = all.indexOf(q, i + q.length)) {
      const r = document.createRange();
      r.setStart(...spot(i, false)); r.setEnd(...spot(i + q.length, true));
      hits.push(r);
    }
    if (hits.length) {
      const top = scroller.getBoundingClientRect().top;
      at = Math.max(0, hits.findIndex((r) => r.getBoundingClientRect().top >= top));
      show();
    }
    return hits.length;
  }
  return { find, step(d) { if (!hits.length) return -1; at = (at + d + hits.length) % hits.length; show(); return at; }, at: () => at };
}

/** The selection when it began inside `view`, else null. */
function picked(view) {
  const s = getSelection();
  return s && !s.isCollapsed && s.rangeCount && view.contains(s.anchorNode) ? s : null;
}

// --- text and code ---

const pieceOf = (p) => (p.k ? h('span', { class: `tk-${p.k}` }, p.s) : p.s);
const coloured = (text, lang) => highlight(text, lang).flatMap((line, i) => [i ? '\n' : null, ...line.map(pieceOf)]);

/**
 * Lines with their numbers. The whole text is in the page from the start, in chunks of plain text;
 * a chunk gets its numbers and colours when it comes near. So a long file opens at once, its
 * scrollbar is right, and selecting and copying reach all of it.
 */
function textView({ file, name, opts }) {
  const text = file.content || '';
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  if (lines.length > 1 && !lines[lines.length - 1]) lines.pop();
  const widest = lines.reduce((m, l) => Math.max(m, l.length + (l.includes('\t') ? 3 * (l.split('\t').length - 1) : 0)), 0);
  let wrap = opts.wrap ?? (PROSE.test(name) || widest > LONG_LINE);
  const code = h('div', { class: 'dv-code', style: `--gut:${Math.max(2, String(lines.length).length)};--cols:${Math.min(widest, 20000)}` });
  const view = viewOf('dv-text', name, text ? code : nothing('This file is empty.'), text && file.truncated ? cutNote(cutWords(file), opts) : null);
  const scroller = opts.scroller || view;
  const chunks = [], filled = new Set(), near = new Set();
  let colour = null, hits = [], at = -1, later = 0;

  for (let i = 0; text && i < lines.length; i += CHUNK) {
    const part = lines.slice(i, i + CHUNK);
    const n = h('div', { class: 'dv-chunk dv-raw', style: `--n:${part.length}`, dataset: { i: String(chunks.length) } }, `${part.join('\n')}\n`);
    chunks.push(n); code.append(n);
  }
  const bare = (p) => (p.s.endsWith('\r') ? { s: p.s.slice(0, -1), k: p.k } : p);
  const lineRow = (n) => {
    const c = lines[n].length <= LONG_LINE ? colour?.[n] : null;
    return h('div', { class: 'dv-l', dataset: { n: String(n + 1) } }, h('span', { class: 'dv-t' }, c ? c.map(bare).filter((p) => p.s).map(pieceOf) : lines[n]));
  };
  function fill(i, again = false) {
    if (!chunks[i] || (filled.has(i) && !again)) return;
    const s = again ? getSelection() : null;
    if (s && !s.isCollapsed && (chunks[i].contains(s.anchorNode) || chunks[i].contains(s.focusNode))) return;   // a passage the person holds stays
    filled.add(i);
    chunks[i].classList.remove('dv-raw');
    chunks[i].replaceChildren(...lines.slice(i * CHUNK, (i + 1) * CHUNK).map((_, k) => lineRow(i * CHUNK + k)));
  }
  const paint = () => { if (hits.length) paintFound(hits.filter((x) => near.has(Math.floor(x.n / CHUNK))).map(rangeOf), at >= 0 ? rangeOf(hits[at]) : null); };
  const seen = new IntersectionObserver((list) => {
    for (const e of list) { const i = +e.target.dataset.i; if (e.isIntersecting) { near.add(i); fill(i); } else near.delete(i); }
    paint();
  }, { root: scroller, rootMargin: '800px 0px' });
  chunks.forEach((c) => seen.observe(c));

  const lang = langOf(name);
  const tint = () => { colour = highlight(text, lang); for (const i of [...filled]) fill(i, true); paint(); };
  if (lang && text) { if (text.length <= COLOUR_NOW) colour = highlight(text, lang); else later = setTimeout(tint, 60); }

  const setWrap = (on) => { wrap = !!on; code.classList.toggle('wrap', wrap); };
  setWrap(wrap);

  const rowOf = (n) => { fill(Math.floor(n / CHUNK)); return chunks[Math.floor(n / CHUNK)].children[n % CHUNK]; };
  function rangeOf({ n, c, len }) {
    const r = document.createRange(), w = document.createTreeWalker(rowOf(n), NodeFilter.SHOW_TEXT);
    let past = 0, open = false;
    for (let t; (t = w.nextNode()); past += t.data.length) {
      if (!open && c < past + t.data.length) { r.setStart(t, c - past); open = true; }
      if (open && c + len <= past + t.data.length) { r.setEnd(t, c + len - past); break; }
    }
    return r;
  }
  function firstLine() {
    const top = scroller.getBoundingClientRect().top;
    const c = chunks.findIndex((x) => x.getBoundingClientRect().bottom > top + 1);
    if (c < 0) return 0;
    fill(c);
    const k = [...chunks[c].children].findIndex((x) => x.getBoundingClientRect().bottom > top + 1);
    return c * CHUNK + Math.max(0, k);
  }
  const show = () => { reveal(view, scroller, rangeOf(hits[at]).getBoundingClientRect()); paint(); };

  /** The line and column of a place in the page. */
  function spot(node, off) {
    const e = node.nodeType === 1 ? node : node.parentElement, row = e?.closest('.dv-l'), chunk = e?.closest('.dv-chunk');
    const before = (box) => { const r = document.createRange(); r.selectNodeContents(box); r.setEnd(node, off); return r.toString(); };
    if (row) return { n: +row.dataset.n - 1, c: before(row).length };
    if (chunk?.classList.contains('dv-raw')) { const b = before(chunk).split('\n'); return { n: +chunk.dataset.i * CHUNK + b.length - 1, c: b[b.length - 1].length }; }
    if (chunk) return { n: +chunk.dataset.i * CHUNK + off, c: 0 };
    if (node === code) return { n: off * CHUNK, c: 0 };
    const r = document.createRange(); r.selectNodeContents(code);
    return r.comparePoint(node, off) < 0 ? { n: 0, c: 0 } : { n: lines.length, c: 0 };
  }
  function selection() {
    const s = text ? picked(view) : null;
    if (!s) return null;
    const r = s.getRangeAt(0);
    return passage(lines, spot(r.startContainer, r.startOffset), spot(r.endContainer, r.endOffset));
  }
  view.addEventListener('copy', (ev) => { const s = selection(); if (s) { ev.preventDefault(); ev.clipboardData.setData('text/plain', s.text); } });

  return {
    view, body: code, code: true, meta: text ? plural(lines.length, 'line') : '', text: () => text, wrap: () => wrap, setWrap, selection, first: () => (text ? rowOf(firstLine()) : view),
    find(q) {
      hits = []; at = -1; clearFound(); q = q.toLowerCase();
      if (!q || !text) return 0;
      for (let n = 0; n < lines.length && hits.length < MOST_FOUND; n++) {
        const low = lines[n].toLowerCase(), l = low.length === lines[n].length ? low : lines[n];
        for (let c = l.indexOf(q); c >= 0; c = l.indexOf(q, c + q.length)) hits.push({ n, c, len: q.length });
      }
      if (hits.length) { const top = firstLine(); at = Math.max(0, hits.findIndex((x) => x.n >= top)); show(); }
      return hits.length;
    },
    step(d) { if (!hits.length) return -1; at = (at + d + hits.length) % hits.length; show(); return at; },
    at: () => at,
    place: () => { let n = text ? firstLine() : 0; while (n < lines.length - 1 && !lines[n].trim()) n++; return { n, line: lines[n], top: scroller.scrollTop, left: view.scrollLeft, part: n / lines.length }; },
    // The line that was at the top is looked for around where it was, so lines added above do not move the page.
    restore(p) {
      const n = text ? sameLine(lines, p) : -1;
      scroller.scrollTop = p.top;
      if (n >= 0 && n !== p.n) scroller.scrollTop += rowOf(n).getBoundingClientRect().top - rowOf(Math.min(p.n, lines.length - 1)).getBoundingClientRect().top;
      view.scrollLeft = p.left;
    },
    toPart(part) { if (text) scroller.scrollTop += rowOf(Math.min(lines.length - 1, Math.round(part * lines.length))).getBoundingClientRect().top - scroller.getBoundingClientRect().top; },
    destroy() { seen.disconnect(); clearTimeout(later); clearFound(); },
  };
}

/** The line nearest to p.n that reads as p.line did, or -1. */
export function sameLine(lines, p) {
  if (!p.line?.trim()) return -1;
  for (let d = 0; d <= Math.max(p.n, lines.length); d++) {
    if (lines[p.n + d] === p.line) return p.n + d;
    if (lines[p.n - d] === p.line) return p.n - d;
  }
  return -1;
}

/** The text from place a to place b ({ n: line, c: column }, from 0), and the lines it was taken from. */
export function passage(lines, a, b) {
  if (b.n >= lines.length) b = { n: lines.length - 1, c: lines[lines.length - 1].length };
  if (a.n > b.n || (a.n === b.n && a.c >= b.c)) return null;
  const text = a.n === b.n ? lines[a.n].slice(a.c, b.c) : [lines[a.n].slice(a.c), ...lines.slice(a.n + 1, b.n), lines[b.n].slice(0, b.c)].join('\n');
  // Not a line the selection only touched: its end, or the start of the next one.
  const from = a.n < b.n && a.c && a.c >= lines[a.n].length ? a.n + 1 : a.n, to = b.n > from && !b.c ? b.n - 1 : b.n;
  return { text, where: from >= to ? `line ${from + 1}` : `lines ${from + 1}-${to + 1}` };
}

// --- Markdown: rendered, or its source ---

function proseView({ file, name, opts }) {
  const text = file.content || '';
  const front = /^\ufeff?---\r?\n([\s\S]*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)/.exec(text);
  const body = h('article', { class: 'dv-page dv-prose' }, front ? h('pre', { class: 'dv-front', 'aria-label': 'Front matter' }, front[1]) : null,
    md(front ? text.slice(front[0].length) : text, { onPath: opts.onPath, pictures: true }));
  for (const c of body.querySelectorAll('code[data-lang]')) {
    const lang = langOfFence(c.dataset.lang);
    if (lang && c.textContent.length < COLOUR_NOW) clear(c, coloured(c.textContent, lang));
  }
  return pageView(body, { name, opts, empty: !text.trim(), cut: file.truncated ? cutWords(file) : '', text: () => text });
}

/** A reading column: Markdown and Word. */
function pageView(body, { name, opts, empty, cut = '', text }) {
  const view = viewOf('dv-read', name, empty ? nothing('This file is empty.') : body, cut ? cutNote(cut, opts) : null);
  const scroller = opts.scroller || view;
  return {
    view, body, text, meta: '', ...textFinder(body, view, scroller), ...keepTop(view, opts), first: () => body,
    selection: () => { const s = picked(view); return s ? { text: s.toString(), where: '' } : null; },
    toPart: (p) => { scroller.scrollTop = p * (scroller.scrollHeight - scroller.clientHeight); },
    destroy: clearFound,
  };
}

function markdownView(ctx) {
  const { box, opts } = ctx, ctl = {};
  let source = !!opts.source, now = null;
  const draw = (part) => {
    now?.destroy();
    const one = now = (source ? textView : proseView)(ctx);
    Object.assign(ctl, { code: false, wrap: null, setWrap: null }, one, {
      source: () => source,
      setSource(on) { if (!!on !== source) { const p = one.place().part; source = !!on; draw(p); } },
    });
    const choice = opts.tools === false ? null : h('div', { class: 'dv-inline' }, segmented('Show the file as', [['', 'Rendered'], ['1', 'Source']], source ? '1' : '', (v) => ctl.setSource(!!v)));
    clear(box, choice, one.view);
    if (part) one.toPart(part);
  };
  draw(0);
  return ctl;
}

// --- Word ---

const runNode = (r) => {
  let n = r.s;
  for (const [k, tag] of [['x', 'del'], ['u', 'u'], ['i', 'em'], ['b', 'strong']]) if (r[k]) n = h(tag, null, n);
  return r.href && SAFE_LINK.test(r.href) ? h('a', { class: 'md-link', href: r.href, target: '_blank', rel: 'noopener noreferrer', title: r.href }, n) : n;
};
const runsOf = (runs) => (runs || []).map(runNode);

/** The blocks as elements; list items nest by their level, and a numbered list counts by itself. */
export function wordBlocks(blocks) {
  const out = [];
  let lists = [];              // the open lists, outermost first: { tag, node, last (its newest item) }
  for (const b of blocks || []) {
    if (b.t !== 'li') lists = [];
    if (b.t === 'li') {
      const level = Math.min(8, Math.max(0, b.level || 0)), tag = b.ordered ? 'ol' : 'ul';
      lists.length = Math.min(lists.length, level + 1);
      if (lists.length === level + 1 && lists[level].tag !== tag) lists.length = level;
      while (lists.length <= level) {
        const list = { tag, node: h(tag, { class: 'md-list' }), last: null }, up = lists[lists.length - 1];
        if (up && !up.last) { up.last = h('li', { class: 'dv-bare' }); up.node.append(up.last); }
        if (up) up.last.append(list.node); else out.push(list.node);
        lists.push(list);
      }
      lists[level].last = h('li', null, runsOf(b.runs));
      lists[level].node.append(lists[level].last);
    } else if (b.t === 'h') out.push(h(`h${Math.min(6, Math.max(1, b.level || 1) + 2)}`, { class: 'md-h' }, runsOf(b.runs)));
    else if (b.t === 'table') out.push(h('div', { class: 'md-table-wrap' }, h('table', { class: 'md-table' }, h('tbody', null, (b.rows || []).map((r) => h('tr', null, r.map((c) => h('td', null, runsOf(c)))))))));
    else if (b.t === 'img') out.push(/^data:image\/(png|jpeg|gif|webp|bmp)[;,]/i.test(b.src || '') ? h('img', { class: 'dv-pic', src: b.src, alt: b.alt || 'Picture in the document' })
      : h('p', { class: 'dv-nopic' }, icon('image'), h('span', null, `A picture that cannot be shown here${b.alt ? `: ${b.alt}` : ''}`)));
    else if ((b.runs || []).some((r) => r.s.trim())) out.push(h('p', { class: 'md-p' }, runsOf(b.runs)));
  }
  return out;
}

function wordView({ box, file, name, opts }) {
  const nodes = wordBlocks(file.blocks), body = h('article', { class: 'dv-page dv-prose' }, nodes);
  const ctl = pageView(body, { name, opts, empty: !nodes.length, text: () => nodes.map((n) => n.innerText ?? n.textContent).join('\n\n') });
  clear(box, ctl.view);
  return ctl;
}

// --- sheets ---

export const colName = (i) => { let s = ''; for (i += 1; i; i = Math.floor((i - 1) / 26)) s = String.fromCharCode(65 + ((i - 1) % 26)) + s; return s; };
const NUMBER = /^[-+(]?[$€£¥₹]?\s?\d[\d,. ]*\)?\s?%?$/;

function gridOf(sheet, name, opts) {
  const rows = sheet.rows || [], cols = rows.reduce((m, r) => Math.max(m, r.length), 0), empty = !cols;
  const width = Array.from({ length: cols }, (_, c) => {
    let w = 6;
    for (let r = 0; r < rows.length && r < 300; r++) w = Math.max(w, Math.min(36, (rows[r][c] || '').length));
    return w + 3;
  });
  const gut = Math.max(2, String(rows.length).length) + 3, parts = [], filled = new Set();
  const table = empty ? null : h('table', { class: 'dv-grid', 'aria-label': sheet.name || name, 'aria-rowcount': String(rows.length), style: `width:${width.reduce((a, b) => a + b, gut)}ch` },
    h('colgroup', null, h('col', { style: `width:${gut}ch` }), width.map((w) => h('col', { style: `width:${w}ch` }))),
    h('thead', null, h('tr', null, h('th', { class: 'dv-corner' }), width.map((_, c) => h('th', { scope: 'col', 'aria-label': `Column ${colName(c)}`, dataset: { h: colName(c) } })))));
  for (let i = 0; table && i < rows.length; i += ROWS) {
    const b = h('tbody', { dataset: { i: String(parts.length) } }, h('tr', { class: 'dv-gap', style: `--n:${Math.min(ROWS, rows.length - i)}` }, h('td', { colspan: String(cols + 1) })));
    parts.push(b); table.append(b);
  }
  const view = viewOf('dv-sheet', name, table || nothing('This sheet is empty.'),
    sheet.more ? cutNote(`The sheet goes on: ${plural(rows.length, 'row')} and ${plural(cols, 'column')} of it are shown.`, opts) : null);
  const scroller = opts.scroller || view;
  function fill(i) {
    if (!parts[i] || filled.has(i)) return;
    filled.add(i);
    parts[i].replaceChildren(...rows.slice(i * ROWS, (i + 1) * ROWS).map((r, k) => h('tr', { dataset: { r: String(i * ROWS + k) } },
      h('th', { scope: 'row', 'aria-label': `Row ${i * ROWS + k + 1}`, dataset: { h: String(i * ROWS + k + 1) } }),
      width.map((w, c) => { const v = r[c] || ''; return h('td', { class: NUMBER.test(v) ? 'num' : null, title: v.length > w - 2 ? v.slice(0, 600) : null }, v.replace(/\s*\n\s*/g, ' ')); }))));
  }
  const seen = new IntersectionObserver((list) => { for (const e of list) if (e.isIntersecting) fill(+e.target.dataset.i); }, { root: scroller, rootMargin: '600px 0px' });
  parts.forEach((p) => seen.observe(p));

  let hits = [], at = -1, lit = null;
  const cell = ([r, c]) => { const i = Math.floor(r / ROWS); fill(i); return parts[i].children[r % ROWS].children[c + 1]; };
  const show = () => { lit?.classList.remove('dv-hit'); lit = cell(hits[at]); lit.classList.add('dv-hit'); reveal(view, scroller, lit.getBoundingClientRect()); };
  // The passage as the sheet holds it: cells parted by tabs, also from rows not drawn yet.
  function selection() {
    const s = empty ? null : picked(view);
    if (!s) return null;
    const spot = (node, off, end) => {
      const e = node.nodeType === 1 ? node : node.parentElement, tr = e.closest('tr[data-r]'), td = e.closest('td, th'), body = e.closest('tbody');
      if (tr && td) return [+tr.dataset.r, Math.max(0, td.cellIndex - 1)];
      if (tr) return [+tr.dataset.r, Math.max(0, off - (end ? 2 : 1))];
      if (body) return [+body.dataset.i * ROWS + off, 0];
      return end ? [rows.length - 1, cols - 1] : [0, 0];
    };
    const r = s.getRangeAt(0), a = spot(r.startContainer, r.startOffset, false), b = spot(r.endContainer, r.endOffset, true);
    if (a[0] === b[0] && a[1] === b[1]) return { text: s.toString().trim(), where: '' };
    const out = [];
    for (let n = a[0]; n <= Math.min(b[0], rows.length - 1); n++) out.push(rows[n].slice(n === a[0] ? a[1] : 0, n === b[0] ? b[1] + 1 : undefined).join('\t'));
    return { text: out.join('\n'), where: '' };
  }
  view.addEventListener('copy', (ev) => { const s = selection(); if (s) { ev.preventDefault(); ev.clipboardData.setData('text/plain', s.text); } });
  return {
    view, body: table || view, meta: empty ? '' : plural(rows.length, 'row'), text: () => rows.map((r) => r.join('\t')).join('\n'), selection, first: () => table || view, ...keepTop(view, opts),
    find(q) {
      hits = []; at = -1; lit?.classList.remove('dv-hit'); lit = null; q = q.toLowerCase();
      if (!q || empty) return 0;
      rows.forEach((r, i) => r.forEach((v, c) => { if (hits.length < MOST_FOUND && v.toLowerCase().includes(q)) hits.push([i, c]); }));
      if (hits.length) { at = 0; show(); }
      return hits.length;
    },
    step(d) { if (!hits.length) return -1; at = (at + d + hits.length) % hits.length; show(); return at; },
    at: () => at,
    destroy: () => seen.disconnect(),
  };
}

function sheetView({ box, file, name, opts }) {
  const sheets = file.sheets || [], ctl = {};
  let n = Math.min(Math.max(0, opts.sheet || 0), Math.max(0, sheets.length - 1)), now = null;
  const draw = () => {
    now?.destroy();
    const one = now = gridOf(sheets[n] || { rows: [] }, name, opts);
    const pick = opts.tools === false || sheets.length < 2 ? null : createSelect('Sheet', sheets.map((s, i) => [String(i), s.name]), String(n));
    pick?.addEventListener('change', () => ctl.setSheet(+pick.value));
    clear(box, pick ? h('div', { class: 'dv-inline' }, pick) : null, one.view);
    Object.assign(ctl, one, { sheets: sheets.map((s) => s.name), sheet: () => n, setSheet(i) { if (i !== n && sheets[i]) { n = i; draw(); } } });
  };
  draw();
  return ctl;
}

// --- a picture, a PDF, and what cannot be shown ---

function imageView({ box, file, name, opts }) {
  const img = h('img', { class: 'dv-img', alt: name, draggable: 'false' });
  const view = viewOf('dv-image', name, img);
  let full = false;
  const ctl = { view, body: view, meta: '', picture: true, full: () => full, destroy() {}, ...keepTop(view, opts),
    setFull(on) { full = !!on; view.classList.toggle('full', full); opts.onChange?.(); } };
  img.addEventListener('load', () => { ctl.meta = `${img.naturalWidth} × ${img.naturalHeight}`; opts.onChange?.(); });
  img.addEventListener('error', () => {
    ctl.picture = false;
    clear(view, h('div', { class: 'dv-state', role: 'alert' }, icon('alert'), h('p', { class: 'dv-state-h' }, 'This picture is damaged.'), h('p', { class: 'dv-state-p' }, 'The file ends early, or it is not the kind its name says.')));
    opts.onChange?.();
  });
  img.addEventListener('click', () => ctl.setFull(!full));
  if (/^data:image\//i.test(file.content || '')) img.src = file.content;
  clear(box, view);
  return ctl;
}

async function pdfView({ box, name, bytes, still, opts }) {
  const { openPdf } = await import('../ui/pdfview.js');
  if (!still()) return { destroy() {} };
  // Read again: the pages in sight stay until the new ones are ready (ui/pdfview.js), at the same place.
  const old = opts.was?.pdf ? opts.was : null, view = old?.view || viewOf('dv-pdf', name);
  const at = old?.pdf.place(), zoom = old && !old.pdf.fits() ? old.pdf.zoom() : null;
  if (!old) clear(box, view);
  let why = '';
  const pdf = await openPdf(view, bytes, { onPage: (n) => opts.onPage?.(n), onError: (words) => { why = words; }, at });
  if (!pdf) {
    if (still()) old?.destroy();
    return still() ? binaryView({ box, opts, file: { why } }) : { destroy() {} };
  }
  view.querySelector('.pdfv')?.removeAttribute('tabindex');      // the view is the Tab stop
  if (zoom) pdf.setZoom(zoom);
  let found = 0;
  return {
    view, body: view, pdf, meta: '', first: () => view, at: () => pdf.hit() - 1,
    async find(q) { found = await pdf.find(q); return found; },
    step(d) { return (found ? (d > 0 ? pdf.next() : pdf.prev()) : 0) - 1; },
    selection() { const s = picked(view); if (!s) return null; const n = pdf.pageOf(s.getRangeAt(0).startContainer); return { text: s.toString(), where: n ? `page ${n}` : '' }; },
    destroy: () => pdf.destroy(),
  };
}

function binaryView({ box, file, opts }) {
  const view = h('div', { class: 'dv-state' }, icon('file'), h('p', { class: 'dv-state-h' }, 'This file cannot be shown here.'),
    h('p', { class: 'dv-state-p' }, file.why || 'It is not text, a document or a picture.'),
    opts.folder ? h('div', { class: 'dv-state-acts' }, button('Show in folder', opts.folder)) : null);
  clear(box, view);
  return { view, meta: '', destroy() {} };
}

const KINDS = {
  text(ctx) {
    if (MARKDOWN.test(ctx.name)) return markdownView(ctx);
    const ctl = textView(ctx);
    clear(ctx.box, ctl.view);
    return ctl;
  },
  image: imageView, pdf: pdfView, doc: wordView, sheet: sheetView, binary: binaryView,
};
