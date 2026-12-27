// Shared by both composers (new task and the task's own box): the "/" menu and attachments.
import { h, clear } from '../dom.js';
import { icon } from '../icons.js';
import { get, post } from '../api.js';

// --- the composer's menu and coloured words (docs/designs/command-highlight.md) ---
// "/" at the start lists the app's commands and the person's custom ones (GET /api/commands);
// after a command with choices, its arguments; "@" lists paths in the working folder
// (GET /api/complete/path). Only what is valid is coloured, with the rules of cuse/tui/highlight.py.

let commands = null;
function loadCommands() {
  if (!commands) commands = get('/api/commands').catch(() => []);
  return commands;
}

/** A path typed after @ as folder/name with forward slashes, or null when it would leave the working folder. */
export function safeRel(rel) {
  rel = String(rel || '').replace(/\\/g, '/');
  if (!rel || rel.startsWith('/') || /^[A-Za-z]:/.test(rel)) return null;
  const parts = rel.split('/').filter(Boolean);
  if (parts.includes('..')) return null;
  return parts.join('/') + (rel.endsWith('/') && parts.length ? '/' : '');
}

/** [start, end, kind] for each coloured word: cmd, arg, file. ctx: isCommand(name), choices(name) -> [[value, meta]], exists(rel) -> bool. */
// Commands that may sit later in a prompt and run when the turn ends (prompt-diffs-screens.md):
// only these are coloured mid-line, since any other /word there would not run.
export const AFTER = ['/usage', '/cost', '/context', '/help', '/commands'];
/** [start, end, name] of each run-after command in a prompt that is not itself a command. */
export function later(text, isCommand = () => true) {
  if (!text || /^[/!]/.test(text)) return [];
  return [...text.matchAll(/(?<=\s)\/([A-Za-z][\w-]*)(?=\s|$)/g)]
    .filter((m) => AFTER.includes(`/${m[1].toLowerCase()}`) && isCommand(m[1].toLowerCase()) && !/^\s*>/.test(text.slice(text.lastIndexOf('\n', m.index) + 1, m.index)))   // a quoted line runs nothing
    .map((m) => [m.index, m.index + m[0].length, `/${m[1].toLowerCase()}`]);
}
/** [the prompt without its run-after commands, those commands in order]. */
export function splitLater(text, isCommand) {
  const found = later(text, isCommand);
  for (const [s, e] of [...found].reverse()) text = text.slice(0, s) + text.slice(e);
  if (found.length) text = text.replace(/^(?!\s*>).*$/gm, (l) => l.replace(/[ \t]{2,}/g, ' '));   // the gap a command left; quoted code keeps its spaces
  return [text.trim(), found.map((f) => f[2])];
}

export function spans(text, { isCommand, choices, exists }) {
  const out = later(text, isCommand).map(([s, e]) => [s, e, 'cmd']);
  if (text.startsWith('/')) {
    const m = /^\S+/.exec(text);
    const name = m ? m[0].slice(1).toLowerCase() : '';
    if (name && isCommand(name)) {
      out.push([0, m[0].length, 'cmd']);
      const values = new Set((choices(name) || []).map(([v]) => String(v).toLowerCase()));
      if (values.size) {
        const re = /\S+/g; re.lastIndex = m[0].length;
        for (let w; (w = re.exec(text));) if (!w[0].startsWith('@') && values.has(w[0].toLowerCase())) out.push([w.index, w.index + w[0].length, 'arg']);
      }
    }
  }
  for (const m of text.matchAll(/(^|\s)@(\S+)/g)) {
    const s = m.index + m[1].length;
    let rel = m[2];
    if (!exists(rel)) {                       // "see @a.txt, then": the comma is not the path's
      rel = rel.replace(/[,.;:!?)\]}'"]+$/, '');
      if (!rel || rel === m[2] || !exists(rel)) continue;
    }
    out.push([s, s + 1 + rel.length, 'file']);
  }
  return out.sort((a, b) => a[0] - b[0]);
}

// Folder listings, kept 2 s: the @ menu and the colour share them.
const listings = new Map();      // `${workdir}|${folder}` -> { at, entries, wait }
function listing(workdir, folder, onReady) {
  const key = `${workdir}|${folder}`;
  const hit = listings.get(key);
  if (hit && (hit.wait || Date.now() - hit.at < 2000)) { if (hit.wait && onReady) hit.wait.then(onReady); return hit.entries; }
  const row = { at: Date.now(), entries: hit?.entries || null, wait: null };
  const q = new URLSearchParams({ q: folder ? `${folder}/` : '', ...(workdir ? { workdir } : {}) });
  row.wait = get(`/api/complete/path?${q}`).then((r) => { row.entries = Array.isArray(r?.entries) ? r.entries : []; }, () => { row.entries = []; })
    .finally(() => { row.at = Date.now(); row.wait = null; });
  if (onReady) row.wait.then(onReady);
  if (listings.size > 64) listings.clear();
  listings.set(key, row);
  return row.entries;
}
const sameName = (a, b) => a.toLowerCase() === b.toLowerCase();     // Windows: names are case-blind

/** A row's name: the typed part bold, all in its kind's colour. */
function rowName(typed, name, kind) {
  const n = name.toLowerCase().startsWith(typed.toLowerCase()) ? typed.length : 0;
  return h('span', { class: `mono tok-${kind}` }, n ? h('b', null, name.slice(0, n)) : null, name.slice(n));
}

/**
 * The menu above `ta` and the colour inside it. local: [[cmd, what]] answered by the caller
 * (onLocal(cmd)); a custom command inserts "/name " and shows its hint as the placeholder, and
 * the server expands it when the text is sent. workdir(): the folder @paths are under ("" for
 * the default). Returns { root, field, open() }: put `field` where the textarea would go.
 */
export function slashMenu(ta, { local = [], onLocal = null, workdir = () => '' } = {}) {
  // Option A (prompt-diffs-screens.md, 2): a solid band joined to the top of the box, a foot row.
  const list = h('ul', { class: 'cmd-list', role: 'listbox', 'aria-label': 'Suggestions' });
  const wrap = h('div', { class: 'cmd-pick', hidden: true }, list);
  list.id = `cmd-pick-${Math.random().toString(36).slice(2, 8)}`;
  ta.setAttribute('aria-controls', list.id);
  ta.setAttribute('aria-autocomplete', 'list');
  const basePlaceholder = ta.placeholder;
  let at = 0, picks = [], custom = [], escaped = false;
  const all = () => [...local.map(([c, what]) => ({ cmd: c, what, local: true, choices: [] })),
    ...custom.map((c) => ({ cmd: `/${c.name}`, what: c.description || '', level: c.level, hint: c.hint || '', choices: Array.isArray(c.choices) ? c.choices : [] }))];
  const ctx = {
    isCommand: (name) => all().some((p) => sameName(p.cmd, `/${name}`)),
    choices: (name) => all().find((p) => sameName(p.cmd, `/${name}`))?.choices || [],
    exists: (rel) => {
      rel = safeRel(rel);
      if (!rel) return false;
      const dir = rel.endsWith('/'), [folder, name] = split(rel.replace(/\/$/, ''));
      const entries = listing(workdir(), folder, paint);
      const e = entries && entries.find((x) => sameName(x.name, name));
      return !!e && (e.dir || !dir);
    },
  };
  const split = (rel) => { const i = rel.lastIndexOf('/'); return i < 0 ? ['', rel] : [rel.slice(0, i), rel.slice(i + 1)]; };
  const hl = highlight(ta, ctx);
  const paint = hl.paint;
  loadCommands().then((rows) => { custom = Array.isArray(rows) ? rows : []; paint(); });

  // What the caret is in: { kind, typed, from } or null.
  function word() {
    const v = ta.value, end = ta.selectionStart;
    if (ta.selectionEnd !== end) return null;
    const before = v.slice(0, end);
    if (/^\/\S*$/.test(v) && end === v.length) return { kind: 'cmd', typed: v, from: 0 };
    const mid = /\s(\/\S*)$/.exec(before);
    if (mid && !/^[/!]/.test(v)) return { kind: 'cmd', typed: mid[1], from: end - mid[1].length, later: true };
    const at_ = /(^|\s)@(\S*)$/.exec(before);
    if (at_) return { kind: 'file', typed: at_[2], from: end - at_[2].length - 1 };
    const arg = /^\/(\S+) (?:[^\n]* )?(\S*)$/.exec(before);
    if (arg && ctx.choices(arg[1].toLowerCase()).length) return { kind: 'arg', typed: arg[2], from: end - arg[2].length, name: arg[1].toLowerCase() };
    return null;
  }
  function find(w) {
    if (!w) return [];
    if (w.kind === 'cmd') return all().filter((p) => p.cmd.toLowerCase().startsWith(w.typed.toLowerCase()) && (!w.later || AFTER.includes(p.cmd.toLowerCase())))
      .map((p) => ({ ...p, kind: 'cmd', label: p.cmd, text: p.cmd, what: w.later ? `${p.what} (after this turn)` : p.what }));
    if (w.kind === 'arg') return ctx.choices(w.name).filter(([v]) => String(v).toLowerCase().startsWith(w.typed.toLowerCase()))
      .map(([v, meta]) => ({ kind: 'arg', label: String(v), text: String(v), what: meta || '' }));
    const rel = safeRel(w.typed) ?? (w.typed ? null : '');
    if (rel === null) return [];
    const [folder, prefix] = split(rel);
    const entries = listing(workdir(), folder, draw) || [];
    return entries.filter((e) => e.name.toLowerCase().startsWith(prefix.toLowerCase())).slice(0, 60)
      .map((e) => { const p = (folder ? `${folder}/` : '') + e.name + (e.dir ? '/' : ''); return { kind: 'file', label: p, text: `@${p}`, dir: e.dir, what: e.dir ? 'folder' : '' }; });
  }
  function draw() {
    const w = word();
    picks = escaped ? [] : find(w);
    wrap.hidden = !picks.length;
    ta.setAttribute('aria-expanded', String(!!picks.length));
    if (!picks.length) { ta.removeAttribute('aria-activedescendant'); return; }
    at = Math.min(at, picks.length - 1);
    const typed = w.kind === 'cmd' ? w.typed : w.kind === 'file' ? (safeRel(w.typed) || '') : w.typed;
    clear(list, picks.map((p, i) => h('li', {
      id: `${list.id}-${i}`, role: 'option', 'aria-selected': String(i === at), class: i === at ? 'on' : '',
      onmousedown: (ev) => { ev.preventDefault(); choose(i); },
    }, rowName(typed, p.label, p.kind), p.what ? h('span', { class: 'cmd-what' }, p.what) : null, p.level ? h('span', { class: 'cmd-level' }, p.level) : null)));
    ta.setAttribute('aria-activedescendant', `${list.id}-${at}`);
    list.children[at]?.scrollIntoView?.({ block: 'nearest' });
  }
  function put(from, text) {
    const end = ta.selectionStart;
    ta.setRangeText(text, from, end, 'end');
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    ta.focus();
  }
  function choose(i) {
    const p = picks[i], w = word();
    if (!p || !w) return;
    wrap.hidden = true;
    if (p.kind === 'cmd' && w.later) { put(w.from, `${p.text} `); return; }
    if (p.kind === 'cmd') {
      if (p.local && onLocal) { ta.value = p.cmd; onLocal(p.cmd); return; }
      ta.placeholder = p.hint || basePlaceholder;
      ta.value = `${p.cmd} `;
      ta.setSelectionRange(ta.value.length, ta.value.length);
      ta.dispatchEvent(new Event('input', { bubbles: true }));
      ta.focus();
      return;
    }
    put(w.from, p.kind === 'arg' ? `${p.text} ` : p.text);     // a folder keeps its / and lists what is in it
  }
  /** Tab, shell-style: one match is taken; several fill their common start; else the menu shows. */
  function tab() {
    const w = word(), found = find(w);
    if (!found.length) return false;
    if (found.length === 1) { picks = found; choose(0); return true; }
    const texts = found.map((p) => p.text.toLowerCase());
    let n = 0;
    while (texts.every((t) => t.length > n && t[n] === texts[0][n])) n++;
    const now = w.kind === 'file' ? `@${w.typed}` : w.typed;
    if (n > now.length) put(w.from, found[0].text.slice(0, n));
    escaped = false; at = 0; draw();
    return true;
  }
  ta.addEventListener('input', () => { at = 0; escaped = false; draw(); if (!ta.value) ta.placeholder = basePlaceholder; });
  ta.addEventListener('click', () => { if (!wrap.hidden || word()) draw(); });
  ta.addEventListener('blur', () => { wrap.hidden = true; });
  // Capture: the menu's keys run before the composer's own Enter and Escape.
  ta.addEventListener('keydown', (ev) => {
    if (ev.isComposing) return;
    if (ev.key === 'Tab' && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
      if (!wrap.hidden && picks.length) {
        ev.preventDefault(); ev.stopImmediatePropagation();
        if (ev.shiftKey) { at = (at + picks.length - 1) % picks.length; draw(); } else choose(at);
      } else if (!ev.shiftKey && tab()) { ev.preventDefault(); ev.stopImmediatePropagation(); }
      return;                                     // nothing to complete: Tab moves focus as usual
    }
    if (wrap.hidden || !picks.length) return;
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') { ev.preventDefault(); ev.stopImmediatePropagation(); at = (at + (ev.key === 'ArrowDown' ? 1 : picks.length - 1)) % picks.length; draw(); }
    else if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); ev.stopImmediatePropagation(); choose(at); }
    else if (ev.key === 'Escape') { ev.preventDefault(); ev.stopImmediatePropagation(); escaped = true; wrap.hidden = true; }
  }, true);
  return { root: wrap, field: hl.field, open: () => !wrap.hidden, paint };
}

/**
 * The textarea's words in colour: a mirror behind it holds the same text with the valid words in
 * spans, and the textarea's own text is transparent (its caret and selection stay). Without
 * ResizeObserver the textarea is left plain. Returns { field, paint }.
 */
export function highlight(ta, ctx) {
  const field = h('div', { class: 'hl-wrap' });
  if (typeof ResizeObserver !== 'function') { field.append(ta); return { field, paint: () => {} }; }
  const mirror = h('div', { class: 'hl-mirror', 'aria-hidden': 'true' });
  field.append(mirror, ta);
  ta.classList.add('hl-input');
  const COPY = ['fontFamily', 'fontSize', 'fontWeight', 'fontStyle', 'letterSpacing', 'lineHeight', 'textIndent', 'textTransform', 'wordSpacing', 'tabSize',
    'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'borderTopWidth', 'borderRightWidth', 'borderBottomWidth', 'borderLeftWidth', 'boxSizing'];
  function place() {
    const cs = getComputedStyle(ta);
    for (const k of COPY) mirror.style[k] = cs[k];
    mirror.style.top = `${ta.offsetTop}px`;
    mirror.style.left = `${ta.offsetLeft}px`;
    // clientWidth leaves out a scrollbar, so the mirror wraps where the textarea does.
    mirror.style.width = `${ta.clientWidth + parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth)}px`;
    mirror.style.height = `${ta.offsetHeight}px`;
    mirror.scrollTop = ta.scrollTop;
  }
  function paint() {
    const text = ta.value;
    let found = [];
    try { found = text ? spans(text, ctx) : []; } catch { found = []; }
    const parts = [];
    let pos = 0;
    for (const [s, e, kind] of found) {
      if (s < pos) continue;
      if (s > pos) parts.push(text.slice(pos, s));
      parts.push(h('span', { class: `tok-${kind}` }, text.slice(s, e)));
      pos = e;
    }
    parts.push(`${text.slice(pos)} `);           // a last empty line keeps its height
    clear(mirror, parts);
    field.classList.toggle('hl-on', found.length > 0);
    // The line's lead: the kind starting at its first column, whose colour the box takes (prompt-diffs-screens.md, 1).
    const lead = found.length && found[0][0] === 0 && ['cmd', 'file', 'shell'].includes(found[0][2]) ? found[0][2] : '';
    if (lead) field.dataset.lead = lead; else delete field.dataset.lead;
    place();
  }
  ta.addEventListener('input', paint);
  ta.addEventListener('scroll', () => { mirror.scrollTop = ta.scrollTop; });
  // Code that sets .value (a draft, a cleared box) fires no input event: repaint on every set,
  // so the transparent text never sits over an old mirror.
  const own = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
  if (own?.get && own?.set) {
    Object.defineProperty(ta, 'value', { configurable: true, get() { return own.get.call(this); }, set(v) { own.set.call(this, v); paint(); } });
  }
  new ResizeObserver(place).observe(ta);
  requestAnimationFrame(paint);
  return { field, paint };
}

// --- attachments: the paperclip, drag and drop, pasted images ---

const MAX = 25 * 1024 * 1024;

function base64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(',', 2)[1] || '');
    r.onerror = () => reject(new Error(`${file.name} could not be read`));
    r.readAsDataURL(file);
  });
}

/**
 * Files the person attaches, each saved at once in <working folder>/attachments/ (POST
 * /api/attachments). workdir(): the chosen working folder ("" for the default); onError(text).
 * Returns { button, chips, wire(el), suffix(), clear(), busy() }: suffix() is the line the goal
 * gets ("\n\nAttached: attachments/a.png, ...") or "".
 */
export function attachments({ workdir = () => '', onError = () => {} } = {}) {
  const items = [];               // { name, path, url, pending }
  let busyCount = 0;
  const input = h('input', { type: 'file', multiple: true, hidden: true });
  const button = h('button', { class: 'attach-btn', type: 'button', title: 'Attach files or images (25 MB each at most)', 'aria-label': 'Attach files', onclick: () => input.click() }, icon('plus'));
  const chips = h('div', { class: 'attach-chips', hidden: true });
  input.addEventListener('change', () => { add([...input.files]); input.value = ''; });

  function draw() {
    chips.hidden = !items.length;
    // Tiles: a picture shows itself; a document shows its type and name.
    clear(chips, items.map((it) => h('span', { class: `attach-tile${it.url ? ' img' : ' doc'}${it.pending ? ' pending' : ''}`, title: it.path || it.name },
      it.url ? h('img', { src: it.url, alt: it.name })
        : h('span', { class: 'attach-doc' }, icon('file'), h('span', { class: 'attach-ext' }, (it.name.split('.').pop() || '').slice(0, 5).toUpperCase())),
      it.url ? null : h('span', { class: 'attach-name' }, it.name),
      h('button', { type: 'button', class: 'attach-x', 'aria-label': `Remove ${it.name}`, onclick: () => remove(it) }, icon('x')))));
  }
  function remove(it) {
    const i = items.indexOf(it);
    if (i >= 0) items.splice(i, 1);
    if (it.url) URL.revokeObjectURL(it.url);
    draw();
  }
  async function add(files) {
    for (const f of files) {
      if (!f) continue;
      if (f.size > MAX) { onError(`${f.name} is larger than 25 MB.`); continue; }
      if (!f.size) { onError(`${f.name} is empty.`); continue; }
      const it = { name: f.name || 'pasted.png', path: '', url: f.type.startsWith('image/') ? URL.createObjectURL(f) : '', pending: true };
      items.push(it); draw(); busyCount++;
      try {
        const res = await post('/api/attachments', { name: it.name, data: await base64(f), workdir: workdir() || undefined });
        it.path = res.path; it.pending = false; draw();
      } catch (e) { onError(`${it.name}: ${e.message}`); remove(it); }
      finally { busyCount--; }
    }
  }
  /** Drop files on `el`, or paste images into it. */
  function wire(el) {
    el.addEventListener('dragover', (ev) => { if ([...(ev.dataTransfer?.types || [])].includes('Files')) { ev.preventDefault(); el.classList.add('drop-on'); } });
    el.addEventListener('dragleave', () => el.classList.remove('drop-on'));
    el.addEventListener('drop', (ev) => {
      if (!ev.dataTransfer?.files?.length) return;
      ev.preventDefault(); el.classList.remove('drop-on'); add([...ev.dataTransfer.files]);
    });
    el.addEventListener('paste', (ev) => {
      const files = [...(ev.clipboardData?.items || [])].filter((i) => i.kind === 'file').map((i) => i.getAsFile()).filter(Boolean);
      if (files.length) { ev.preventDefault(); add(files); }
    });
  }
  return {
    button, chips, input, wire, add,
    busy: () => busyCount > 0,
    suffix: () => { const done = items.filter((i) => i.path).map((i) => i.path); return done.length ? `\n\nAttached: ${done.join(', ')}` : ''; },
    clear: () => { items.splice(0).forEach((i) => i.url && URL.revokeObjectURL(i.url)); draw(); },
  };
}

// --- the microphone (multimodal.md 4): speak, and the words land in the box ---

const RATE = 16000;
const PART = 600 * 1024;            // base64 characters per request, under the server's body cap

function wav(chunks) {
  const n = chunks.reduce((s, c) => s + c.length, 0);
  const buf = new ArrayBuffer(44 + n * 2);
  const v = new DataView(buf);
  const str = (o, s) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)));
  str(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); str(8, 'WAVE'); str(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, RATE, true); v.setUint32(28, RATE * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, 'data'); v.setUint32(40, n * 2, true);
  let o = 44;
  for (const c of chunks) for (let i = 0; i < c.length; i++, o += 2) v.setInt16(o, Math.max(-1, Math.min(1, c[i])) * 0x7fff, true);
  return new Uint8Array(buf);
}

function b64(bytes) {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

/**
 * The microphone button. A click records (the button shows a stop mark and the seconds); a
 * second click, or [limits] voice.seconds, stops it. The recording goes to POST /api/voice and
 * the words are handed to insert(text) for the person to read and send. onError(text).
 * Returns { button, recording() }.
 */
export function microphone({ insert = () => {}, onError = () => {} } = {}) {
  let rec = null;                   // { ctx, stream, node, chunks, timer, started, limit }
  let busy = false;
  const time = h('span', { class: 'mic-time', hidden: true });
  const button = h('button', { class: 'attach-btn mic-btn', type: 'button', title: 'Speak your message', 'aria-label': 'Speak your message', 'aria-pressed': 'false', onclick: () => (rec ? stop() : start()) }, icon('mic'), time);

  function show() {
    button.classList.toggle('on', !!rec);
    button.classList.toggle('busy', busy);
    button.setAttribute('aria-pressed', rec ? 'true' : 'false');
    button.setAttribute('aria-label', rec ? 'Stop and transcribe' : busy ? 'Transcribing' : 'Speak your message');
    button.title = button.getAttribute('aria-label');
    button.disabled = busy;
    clear(button, [icon(rec ? 'stop' : 'mic'), time]);
    time.hidden = !rec && !busy;
    time.textContent = busy ? '…' : rec ? `${Math.floor((Date.now() - rec.started) / 1000)}s` : '';
  }
  async function start() {
    if (busy) return;
    let limit = 60;
    try { limit = (await get('/api/voice')).seconds || limit; } catch { /* the default */ }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } }); }
    catch (e) { onError(`The microphone could not be opened. Allow cuse to use it in Windows privacy settings.\n${e.message}`); return; }
    const ctx = new AudioContext({ sampleRate: RATE });
    const src = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = [];
    node.onaudioprocess = (ev) => chunks.push(new Float32Array(ev.inputBuffer.getChannelData(0)));
    src.connect(node); node.connect(ctx.destination);
    rec = { ctx, stream, node, chunks, started: Date.now(), limit };
    rec.timer = setInterval(() => { if (rec && Date.now() - rec.started >= rec.limit * 1000) stop(); else show(); }, 250);
    show();
  }
  async function stop() {
    const r = rec;
    if (!r) return;
    rec = null; clearInterval(r.timer);
    r.node.disconnect(); r.stream.getTracks().forEach((t) => t.stop()); r.ctx.close();
    busy = true; show();
    try {
      const data = b64(wav(r.chunks));
      const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
      let res = null;
      for (let part = 0, at = 0; at < data.length; part++, at += PART) {
        const last = at + PART >= data.length;
        res = await post('/api/voice', { id, part, data: data.slice(at, at + PART), last });
      }
      if (res && res.text) insert(res.text);
      else onError('No speech was heard in the recording.');
    } catch (e) { onError(`The recording could not be transcribed.\n${e.message}`); }
    finally { busy = false; show(); }
  }
  show();
  return { button, recording: () => !!rec };
}

/** Put `text` into the textarea `ta` at the caret, spaced from what is there, and tell listeners. */
export function insertAt(ta, text) {
  const a = ta.selectionStart ?? ta.value.length, b = ta.selectionEnd ?? a;
  const before = ta.value.slice(0, a), after = ta.value.slice(b);
  const pad = before && !/\s$/.test(before) ? ' ' : '';
  ta.value = before + pad + text + (after && !/^\s/.test(after) ? ' ' : '') + after;
  const at = (before + pad + text).length;
  ta.focus(); ta.setSelectionRange(at, at);
  ta.dispatchEvent(new Event('input', { bubbles: true }));
}
