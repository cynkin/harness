// Markdown for the agent's answers and the person's notes, built as DOM nodes: every piece of text
// goes in as a text node, so nothing in the text can become markup. No raw HTML passes through.
// Blocks: headings, paragraphs, lists (nested by indent, ordered or not, task boxes), quotes,
// fenced code, tables, rules. Inline: code, bold, italics, strikethrough, links, bare URLs.
// Links: only http, https and mailto; they open outside the app (the shell sends them to the
// default browser). A path the task knows about becomes a button that previews it.

const SAFE = /^(https?:|mailto:)/i;

/**
 * md(text, { onPath }) -> DocumentFragment. onPath(text) returns a click handler for a file path
 * the task knows about (or null), so `report.txt` in an answer opens its preview. `pictures`: a
 * document's `![words](address)` shows its words as a named picture; nothing is ever fetched.
 */
export function md(text, opts = {}) {
  const frag = document.createDocumentFragment();
  const lines = String(text ?? '').replace(/\r\n?/g, '\n').split('\n');
  try { blocks(lines, frag, opts); }
  catch (e) {
    // Whatever the text, the person still reads it: plain, as written.
    console.error(e);
    frag.replaceChildren(el('p', 'md-p md-plain', String(text ?? '')));
  }
  return frag;
}

function el(tag, cls, ...kids) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  for (const k of kids) if (k != null) e.append(k);
  return e;
}

const isFence = (l) => /^\s*(```|~~~)/.test(l);
const isRule = (l) => /^\s*([-*_])(\s*\1){2,}\s*$/.test(l);
const isHead = (l) => /^\s{0,3}#{1,6}\s+\S/.test(l);
const isQuote = (l) => /^\s{0,3}>/.test(l);
const isItem = (l) => /^(\s*)([-*+]|\d{1,3}[.)])\s+/.test(l);
const isTableSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
const isTableRow = (l) => /\|/.test(l);

function blocks(lines, out, opts) {
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (!l.trim()) { i++; continue; }
    if (isFence(l)) {
      const mark = l.trim().slice(0, 3), lang = l.trim().slice(3).trim();
      const body = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(mark)) body.push(lines[i++]);
      i++;
      const code = el('code', null, body.join('\n'));
      if (lang) code.dataset.lang = lang.slice(0, 20);
      out.append(el('pre', 'md-code mono', code));
      continue;
    }
    if (isRule(l)) { out.append(el('hr', 'md-rule')); i++; continue; }
    if (isHead(l)) {
      const m = /^\s*(#{1,6})\s+(.*?)\s*#*\s*$/.exec(l);
      // Headings in an answer sit below the page's own: h3 at most.
      const level = Math.min(6, m[1].length + 2);
      out.append(inline(el(`h${level}`, 'md-h'), m[2], opts));
      i++; continue;
    }
    if (isQuote(l)) {
      const body = [];
      while (i < lines.length && isQuote(lines[i])) body.push(lines[i++].replace(/^\s{0,3}>\s?/, ''));
      const q = el('blockquote', 'md-quote');
      blocks(body, q, opts);
      out.append(q);
      continue;
    }
    if (isTableRow(l) && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const cells = (row) => row.trim().replace(/^\|/, '').replace(/\|$/, '').split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, '|'));
      const head = cells(l);
      const aligns = cells(lines[i + 1]).map((c) => (/^:-+:$/.test(c) ? 'center' : /-:$/.test(c) ? 'right' : ''));
      i += 2;
      const table = el('table', 'md-table');
      const tr = el('tr');
      head.forEach((c, n) => { const th = inline(el('th'), c, opts); if (aligns[n]) th.style.textAlign = aligns[n]; tr.append(th); });
      table.append(el('thead', null, tr));
      const tb = el('tbody');
      while (i < lines.length && lines[i].trim() && isTableRow(lines[i])) {
        const r = el('tr');
        cells(lines[i++]).forEach((c, n) => { const td = inline(el('td'), c, opts); if (aligns[n]) td.style.textAlign = aligns[n]; r.append(td); });
        tb.append(r);
      }
      table.append(tb);
      out.append(el('div', 'md-table-wrap', table));
      continue;
    }
    if (isItem(l)) { i = list(lines, i, out, opts); continue; }
    // A paragraph: lines until a blank line or another block starts.
    const para = [];
    while (i < lines.length && lines[i].trim() && !isFence(lines[i]) && !isHead(lines[i]) && !isQuote(lines[i]) && !isItem(lines[i]) && !isRule(lines[i])
      && !(isTableRow(lines[i]) && i + 1 < lines.length && isTableSep(lines[i + 1]))) para.push(lines[i++]);
    const p = el('p', 'md-p');
    para.forEach((t, n) => {
      if (n) p.append(/ {2}$|\\$/.test(para[n - 1]) ? el('br') : ' ');
      inline(p, t.replace(/\\$/, '').trimEnd(), opts);
    });
    out.append(p);
  }
}

function list(lines, i, out, opts) {
  const first = /^(\s*)([-*+]|\d{1,3}[.)])\s+/.exec(lines[i]);
  const indent = first[1].length, ordered = /\d/.test(first[2]);
  const ul = el(ordered ? 'ol' : 'ul', 'md-list');
  if (ordered && parseInt(first[2], 10) !== 1) ul.start = parseInt(first[2], 10);
  let li = null;
  while (i < lines.length) {
    const l = lines[i];
    if (!l.trim()) {
      // A blank line ends the list unless the next line carries on inside it.
      const next = lines[i + 1];
      if (next && (isItem(next) || /^\s+/.test(next)) && (/^(\s*)/.exec(next)[1].length >= indent)) { i++; continue; }
      break;
    }
    const m = /^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$/.exec(l);
    if (m && m[1].length === indent && /\d/.test(m[2]) === ordered) {
      li = el('li');
      let t = m[3];
      const box = /^\[([ xX])\]\s+/.exec(t);
      if (box) {
        const c = el('span', `md-box${box[1] !== ' ' ? ' on' : ''}`);
        c.setAttribute('role', 'img'); c.setAttribute('aria-label', box[1] !== ' ' ? 'Done' : 'Not done');
        li.append(c); li.classList.add('md-task');
        t = t.slice(box[0].length);
      }
      inline(li, t, opts);
      ul.append(li);
      i++;
      continue;
    }
    if (m && m[1].length > indent && li) { i = list(lines, i, li, opts); continue; }
    if (!m && li && /^\s+/.test(l)) { li.append(' '); inline(li, l.trim(), opts); i++; continue; }
    break;
  }
  out.append(ul);
  return i;
}

// --- inline: one left-to-right scan, longest-known token first ---

const PICTURE = /^!\[([^\]\n]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/;
const TOKENS = [
  [/^`([^`\n]+)`/, (m, o) => code(m[1], o)],
  [/^\*\*(?=\S)([\s\S]*?\S)\*\*/, (m, o) => inline(el('strong'), m[1], o)],
  [/^__(?=\S)([\s\S]*?\S)__(?!\w)/, (m, o) => inline(el('strong'), m[1], o)],
  [/^~~(?=\S)([\s\S]*?\S)~~/, (m, o) => inline(el('del'), m[1], o)],
  [/^\*(?=\S)([^*\n]*?\S)\*/, (m, o) => inline(el('em'), m[1], o)],
  [/^_(?=\S)([^_\n]*?\S)_(?!\w)/, (m, o) => inline(el('em'), m[1], o)],
  [/^\[([^\]\n]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/, (m, o) => link(m[1], m[2], o)],
  [/^<((?:https?:\/\/|mailto:)[^>\s]+)>/, (m) => link(m[1], m[1])],
  [/^(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/, (m) => link(m[1], m[1])],
];

function inline(into, text, opts = {}) {
  let s = String(text ?? ''), buf = '';
  const flush = () => { if (buf) { into.append(buf); buf = ''; } };
  while (s) {
    if (s[0] === '\\' && /^\\[\\`*_~[\]()#>|!-]/.test(s)) { buf += s[1]; s = s.slice(2); continue; }
    let hit = null;
    const pic = opts.pictures && s[0] === '!' ? PICTURE.exec(s) : null;
    if (pic) { flush(); const p = el('span', 'md-pic', pic[1] || 'Picture'); p.title = pic[2]; into.append(p); s = s.slice(pic[0].length); continue; }
    // A word character before _ or a URL keeps it plain (snake_case, a URL mid-word).
    const prev = buf.slice(-1);
    for (const [re, make] of TOKENS) {
      if ((s[0] === '_' || s[0] === 'h') && /\w/.test(prev)) continue;
      const m = re.exec(s);
      if (m) { hit = [m, make]; break; }
    }
    if (!hit) { buf += s[0]; s = s.slice(1); continue; }
    flush();
    into.append(hit[1](hit[0], opts));
    s = s.slice(hit[0][0].length);
  }
  flush();
  return into;
}

function code(text, opts) {
  const open = opts.onPath?.(text);
  if (!open) return el('code', 'inline', text);
  const b = el('button', 'md-path', el('code', 'inline', text));
  b.type = 'button';
  b.title = `Preview ${text}`;
  b.addEventListener('click', open);
  return b;
}

function link(label, href, opts) {
  href = String(href).trim();
  if (!SAFE.test(href)) return document.createTextNode(label === href ? label : `${label} (${href})`);
  const a = el('a', 'md-link');
  a.href = href;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  a.title = href;
  // A bare URL is its own label: plain text, never parsed again.
  if (label === href) a.textContent = label; else inline(a, label, opts || {});
  return a;
}
