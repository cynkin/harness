// Terminal text for the live shell: safe to show. Pure functions, no DOM at import.
// The server already removes every escape except colour; this is the second wall.
// Text reaches the page only through textContent; classes come from the fixed map below.

// One pass over every kind of escape sequence and control character. Colour (SGR) is kept.
const UNSAFE = new RegExp([
  '\\x1b\\[([0-?]*)([ -\\/]*)([@-~])',          // CSI: 1 params, 2 intermediates, 3 final
  '\\x9b[0-?]*[ -\\/]*[@-~]',                  // CSI, 8-bit
  '\\x1b\\][\\s\\S]*?(?:\\x07|\\x1b\\\\|$)',        // OSC (title, links, clipboard) to its end
  '\\x9d[\\s\\S]*?(?:\\x07|\\x9c|\\x1b\\\\|$)',     // OSC, 8-bit
  '\\x1b[PX^_][\\s\\S]*?(?:\\x1b\\\\|$)',          // DCS, SOS, PM, APC
  '\\x1b[ -\\/]*[0-~]?',                       // any other escape, or a lone ESC
  '[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1a\\x1c-\\x1f\\x7f-\\x9f]', // C0 and C1 controls (not \n \t \r)
].join('|'), 'g');

export function stripUnsafe(text) {
  return String(text ?? '').replace(UNSAFE, (m, params, inter, final) => (
    final === 'm' && !inter && /^[0-9;:]*$/.test(params) ? m : ''));
}

// Classes come only from here (never from the text).
const FG = (n) => `t-fg${n}`, BG = (n) => `t-bg${n}`;

/** Text with SGR codes -> [{text, cls}]. cls is '' for plain text. */
export function parseSgr(text) {
  const out = [];
  const st = { b: false, d: false, i: false, u: false, fg: null, bg: null };
  const cls = () => [st.b && 't-b', st.d && 't-d', st.i && 't-i', st.u && 't-u',
    st.fg != null && FG(st.fg), st.bg != null && BG(st.bg)].filter(Boolean).join(' ');
  const push = (t) => { t = t.replace(/\x1b/g, ''); if (t) out.push({ text: t, cls: cls() }); };
  const re = /\x1b\[([0-9;:]*)m/g;
  const s = String(text ?? '');
  let last = 0, m;
  while ((m = re.exec(s))) {
    push(s.slice(last, m.index));
    last = re.lastIndex;
    const p = m[1] === '' ? [0] : m[1].split(/[;:]/).map((x) => (x === '' ? 0 : Number(x)));
    for (let k = 0; k < p.length; k++) {
      const c = p[k];
      if (c === 0) Object.assign(st, { b: false, d: false, i: false, u: false, fg: null, bg: null });
      else if (c === 1) st.b = true;
      else if (c === 2) st.d = true;
      else if (c === 3) st.i = true;
      else if (c === 4) st.u = true;
      else if (c === 22) { st.b = false; st.d = false; }
      else if (c === 23) st.i = false;
      else if (c === 24) st.u = false;
      else if (c >= 30 && c <= 37) st.fg = c - 30;
      else if (c >= 90 && c <= 97) st.fg = c - 90 + 8;
      else if (c >= 40 && c <= 47) st.bg = c - 40;
      else if (c >= 100 && c <= 107) st.bg = c - 100 + 8;
      else if (c === 39) st.fg = null;
      else if (c === 49) st.bg = null;
      else if (c === 38 || c === 48) k += p[k + 1] === 5 ? 2 : p[k + 1] === 2 ? 4 : 0;   // 256 / true colour: ignored
    }
  }
  push(s.slice(last));
  return out;
}

/**
 * Appends text to an array of line strings. "\n" starts a line; a lone "\r" sends the
 * cursor back to the line's start, so the next text replaces that line (a progress bar).
 * Keeps at most `max` lines. Returns the same array.
 */
export function applyChunk(lines, text, max = 2000) {
  if (!lines.length) lines.push('');
  let cr = !!lines.cr;
  for (const tok of String(text ?? '').split(/(\r\n|\n|\r)/)) {
    if (tok === '') continue;
    if (tok === '\r') cr = true;
    else if (tok === '\n' || tok === '\r\n') { cr = false; lines.push(''); }
    else {
      if (cr) { lines[lines.length - 1] = ''; cr = false; }
      lines[lines.length - 1] += tok;
    }
  }
  lines.cr = cr;
  if (lines.length > max) lines.splice(0, lines.length - max);
  return lines;
}

/** The prompt shown before a command. */
export const promptFor = (platform = '') => (/win/i.test(platform) ? 'PS> ' : '$ ');

/** The stored result of a shell_run: output text and exit code, without the wrapper lines. */
export function storedOutput(content) {
  let t = typeof content === 'string' ? content : '';
  t = t.replace(/^\s*<data[^>]*>\s*\n?/, '').replace(/\n?\s*<\/data>\s*$/, '');
  let code = null;
  const m = /^exit (-?\d+)\n?/.exec(t);
  if (m) { code = Number(m[1]); t = t.slice(m[0].length); }
  return { text: t, code };
}
