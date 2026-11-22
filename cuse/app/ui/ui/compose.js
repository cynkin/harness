// Shared by both composers (new task and the task's own box): the "/" menu and attachments.
import { h, clear } from '../dom.js';
import { icon } from '../icons.js';
import { get, post } from '../api.js';

// --- the "/" menu: the app's own commands plus the person's custom ones (GET /api/commands) ---

let commands = null;
function loadCommands() {
  if (!commands) commands = get('/api/commands').catch(() => []);
  return commands;
}

/**
 * A "/" at the start of `ta` lists matching commands above it. local: [[cmd, what]] answered by
 * the caller (onLocal(cmd)); a custom command inserts "/name " and shows its hint as the
 * placeholder, and the server expands it when the text is sent. Returns { root, hidden() }.
 */
export function slashMenu(ta, { local = [], onLocal = null } = {}) {
  const list = h('ul', { class: 'cmd-pick', role: 'listbox', 'aria-label': 'Commands', hidden: true });
  list.id = `cmd-pick-${Math.random().toString(36).slice(2, 8)}`;
  ta.setAttribute('aria-controls', list.id);
  const basePlaceholder = ta.placeholder;
  let at = 0, picks = [], custom = [];
  loadCommands().then((rows) => { custom = Array.isArray(rows) ? rows : []; });
  function draw() {
    const v = ta.value;
    const all = [...local.map(([c, what]) => ({ cmd: c, what, local: true })),
      ...custom.map((c) => ({ cmd: `/${c.name}`, what: c.description || '', level: c.level, hint: c.hint || '' }))];
    picks = /^\/\S*$/.test(v) ? all.filter((p) => p.cmd.toLowerCase().startsWith(v.toLowerCase())) : [];
    list.hidden = !picks.length;
    ta.setAttribute('aria-expanded', String(!!picks.length));
    if (!picks.length) { ta.removeAttribute('aria-activedescendant'); return; }
    at = Math.min(at, picks.length - 1);
    clear(list, picks.map((p, i) => h('li', {
      id: `${list.id}-${i}`, role: 'option', 'aria-selected': String(i === at), class: i === at ? 'on' : '',
      onmousedown: (ev) => { ev.preventDefault(); choose(i); },
    }, h('span', { class: 'mono' }, p.cmd), h('span', { class: 'cmd-what' }, p.what), p.level ? h('span', { class: 'cmd-level' }, p.level) : null)));
    ta.setAttribute('aria-activedescendant', `${list.id}-${at}`);
  }
  function choose(i) {
    const p = picks[i];
    list.hidden = true;
    if (p.local && onLocal) { ta.value = p.cmd; onLocal(p.cmd); return; }
    ta.value = `${p.cmd} `;
    ta.placeholder = p.hint || basePlaceholder;
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
  }
  ta.addEventListener('input', () => { at = 0; draw(); if (!ta.value) ta.placeholder = basePlaceholder; });
  ta.addEventListener('blur', () => { list.hidden = true; });
  // Capture: the menu's keys run before the composer's own Enter and Escape.
  ta.addEventListener('keydown', (ev) => {
    if (list.hidden || !picks.length) return;
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') { ev.preventDefault(); ev.stopImmediatePropagation(); at = (at + (ev.key === 'ArrowDown' ? 1 : picks.length - 1)) % picks.length; draw(); }
    else if ((ev.key === 'Enter' && !ev.shiftKey) || ev.key === 'Tab') { ev.preventDefault(); ev.stopImmediatePropagation(); choose(at); }
    else if (ev.key === 'Escape') { ev.preventDefault(); ev.stopImmediatePropagation(); list.hidden = true; }
  }, true);
  return { root: list, open: () => !list.hidden };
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
