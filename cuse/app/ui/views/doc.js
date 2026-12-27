// The Document module (docs/designs/doc-viewer.md): the files a run wrote, read beside the
// conversation. Each task has its own open files, as tabs; with none in front, the list of the run's
// files shows. The file itself is drawn by views/docbody.js into a box of its own, so a late answer
// can only draw where it belongs.
//
// Expand puts the same element on a stage over the whole workspace, and Esc brings it back. A window
// too narrow to dock a module opens a file there at once, so opening one never seems to do nothing.
import { h, clear, basename, button, copyText } from '../dom.js';
import { icon } from '../icons.js';
import { state, on, run as runOf } from '../store.js';
import { get, post, enc } from '../api.js';
import { toast } from '../app.js';
import { segmented } from '../ui/segmented.js';
import { createSelect } from '../ui/select.js';
import { zoomOf } from '../ui/pop.js';
import { calm, spring } from '../ui/motion.js';
import { quoteFor } from '../ui/docquote.js';
import { drawDoc, dropDoc, clearFound, sizeOf } from './docbody.js';

const norm = (p) => String(p || '').replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();
const parent = (p) => String(p).replace(/[\\/][^\\/]*$/, '');
const WRITES = ['write_file', 'edit_file', 'download', 'move_file'];
const COMMANDS = ['run_code', 'shell_run', 'bash_run', 'convert_document'];

/** The files an event says it changed. */
export function touched(e) {
  if (e.type === 'change') return e.paths || [];
  if (e.type !== 'tool' || !e.changed || !WRITES.includes(e.name)) return [];
  return [e.data?.path, e.args?.dest, e.args?.path].filter(Boolean);
}

/** The run's files for the list: by folder, newest first; pictures cuse took of the screen are left out. */
export function groups(artifacts, events) {
  const last = new Map();
  events.forEach((e, i) => { for (const p of touched(e)) last.set(norm(p), i + 1); });
  const rows = (artifacts || []).filter((a) => a.how !== 'screenshot').map((a) => ({ ...a, at: last.get(norm(a.path)) || 0 })).sort((a, b) => b.at - a.at);
  const by = new Map();
  for (const a of rows) { const k = norm(parent(a.path)); if (!by.has(k)) by.set(k, { folder: parent(a.path), files: [] }); by.get(k).files.push(a); }
  return [...by.values()];
}

/**
 * o: panes, ws, folders() (the task's folders, the working folder first), onPath(sid) (paths in a
 * text that open here), quote(text) (into the message box), before() (another stage makes way).
 */
export function createDocs(o) {
  const tasks = new Map();         // session -> { docs, at (the doc in front, or null: the list), seen (events looked at) }
  let sid = null, staged = false, held = null, finding = false, tick = 0;
  const taskOf = (id) => { if (!tasks.has(id)) tasks.set(id, { docs: [], at: null, seen: -1 }); return tasks.get(id); };
  const front = () => (sid ? taskOf(sid).at : null);

  // --- parts ---
  const files = h('button', { class: 'dv-ic dv-files', type: 'button', 'aria-label': 'Files of this run', title: 'Files of this run', onclick: () => { if (sid) { taskOf(sid).at = null; draw(); focusMain(); } } }, icon('files'));
  const tabs = h('div', { class: 'dv-tabs', role: 'tablist', 'aria-label': 'Open files' });
  const large = h('button', { class: 'dv-ic', type: 'button', onclick: () => { if (staged) leave(); else stage(); } });
  const top = h('div', { class: 'dv-top' }, files, tabs, large);
  const bar = h('div', { class: 'dv-bar', role: 'toolbar', 'aria-label': 'Document' });
  const input = h('input', { class: 'dv-find-in', type: 'text', placeholder: 'Find', 'aria-label': 'Find in this file', spellcheck: 'false', autocomplete: 'off' });
  const count = h('span', { class: 'dv-find-n', role: 'status' });
  const find = h('div', { class: 'dv-find', role: 'search', hidden: true }, icon('search'), input, count,
    ic('chevronUp', 'Previous match (Shift+Enter)', () => step(-1)), ic('chevronDown', 'Next match (Enter)', () => step(1)), ic('x', 'Close Find (Esc)', () => closeFind()));
  const main = h('div', { class: 'dv-main', id: 'dv-main', role: 'tabpanel' });
  const ask = h('button', { class: 'dv-ask', type: 'button', hidden: true, onpointerdown: (ev) => ev.preventDefault(), onclick: () => askNow() }, icon('quote'), h('span', null, 'Ask cuse'), h('span', { class: 'fkbd', 'aria-hidden': 'true' }, 'Enter'));
  const live = h('div', { class: 'sr-only', 'aria-live': 'polite' });
  const root = h('div', { class: 'dv' }, top, bar, find, main, ask, live);
  const stageEl = h('section', { class: 'dv-stage', hidden: true, 'aria-label': 'Document, shown large' });
  o.ws.append(stageEl);

  function ic(name, label, fn, more = {}) { return h('button', { class: 'dv-ic', type: 'button', 'aria-label': label.replace(/ \(.*\)$/, ''), title: label, onclick: fn, ...more }, icon(name)); }

  // --- opening and closing ---

  /** Opens a file of session `id` in the module and puts the focus in it. False when that task is not the one on screen. */
  function open(id, path) {
    if (!id || id !== sid) return false;
    const t = taskOf(id);
    let d = t.docs.find((x) => norm(x.path) === norm(path));
    if (!d) {
      d = { sid: id, path, name: basename(path), ctl: null, place: null, opts: {}, failed: false, box: h('div', { class: 'dv-box' }) };
      t.docs.push(d);
      read(d);
    } else if (d.failed) read(d);
    if (t.at !== d) closeFind(false);
    t.at = d;
    o.before?.();
    show();
    focusMain();
    return true;
  }

  /** The module in sight: docked, or on the stage when the window has no room for a dock. */
  function show() {
    if (!staged) {
      o.panes.reveal('doc', { focus: false });
      if (o.panes.isFolded('doc')) stage();
    }
    draw();
  }

  function read(d, again = false) {
    d.failed = false;
    drawDoc(d.box, d.sid, d.path, {
      ...d.opts, was: again ? d.ctl : null, tools: false,
      ...(d.ctl ? { source: d.ctl.source?.(), wrap: d.ctl.source ? undefined : d.ctl.wrap?.(), sheet: d.ctl.sheet?.() } : {}),
      onPath: o.onPath?.(d.sid), folder: canShow(d) ? () => folderOf(d) : null,
      onChange: () => { if (d === front()) drawBar(); },
      onPage: () => { if (d === front()) pageNumber(d); },
      onFail: () => { d.ctl = null; d.failed = true; if (d === front()) { closeFind(false); drawBar(); } },
      onReady: (ctl) => {
        const first = !d.ctl;
        d.ctl = ctl;
        if (d !== front()) return;
        ctl.view.addEventListener('scroll', () => { moveAsk(); }, { passive: true });
        drawBar();
        if (finding) search();
        if (first && root.contains(document.activeElement) && (document.activeElement === main || main.contains(document.activeElement))) focusMain();
        if (!first) live.textContent = `${d.name} was read again: the run changed it.`;
      },
    });
  }

  function close(d) {
    const t = taskOf(d.sid), i = t.docs.indexOf(d);
    if (i < 0) return;
    dropDoc(d.box); d.ctl?.destroy();
    t.docs.splice(i, 1);
    if (t.at === d) { closeFind(false); t.at = t.docs[Math.min(i, t.docs.length - 1)] || null; }
    draw();
    const next = tabs.querySelector('[aria-selected="true"]');
    if (next) next.focus({ preventScroll: true }); else focusMain();
  }

  function focusMain() {
    requestAnimationFrame(() => {
      if (!root.isConnected) return;
      const d = front();
      (d ? d.ctl?.view || main : main.querySelector('.dv-file:not(:disabled)') || main).focus({ preventScroll: true });
    });
  }

  // --- drawing ---

  function draw() {
    const t = sid ? taskOf(sid) : { docs: [], at: null };
    top.hidden = !t.docs.length && !staged;
    files.setAttribute('aria-pressed', String(!t.at));
    files.classList.toggle('on', !t.at);
    drawTabs(t);
    clear(large, icon(staged ? 'shrink' : 'expand'));
    const word = staged ? 'Back beside the conversation' : 'Expand';
    large.setAttribute('aria-label', word);
    delete large.dataset.tip; large.title = staged ? `${word} (Esc)` : word;
    drawBar();
    if (!t.at) { drawList(); return; }
    main.setAttribute('aria-label', t.at.name);
    main.removeAttribute('tabindex');
    if (main.firstChild !== t.at.box || main.childNodes.length !== 1) {
      keepPlace();
      clear(main, t.at.box);
      held = t.at;
      if (held.top) { const v = held.ctl?.view; if (v) { v.scrollTop = held.top.y; v.scrollLeft = held.top.x; } }
    }
    if (!t.at.ctl) main.tabIndex = -1;
    moveAsk();
  }
  /** Where the file in front stands: an element taken out of the page forgets how far it was scrolled. */
  function keepPlace() { const v = held?.ctl?.view; if (v?.isConnected) held.top = { y: v.scrollTop, x: v.scrollLeft }; }

  function drawTabs(t) {
    const twice = new Set(t.docs.map((d) => d.name).filter((n, i, all) => all.indexOf(n) !== i));
    const had = tabs.contains(document.activeElement);
    clear(tabs, t.docs.map((d) => {
      const on = d === t.at;
      const go = () => { if (t.at !== d) { closeFind(false); t.at = d; draw(); } };
      const b = h('button', { class: 'dv-tab-b', type: 'button', role: 'tab', 'aria-selected': String(on), 'aria-controls': 'dv-main', tabindex: on || (!t.at && d === t.docs[0]) ? '0' : '-1', title: d.path, onclick: () => { go(); focusMain(); } },
        h('span', { class: 'dv-tab-n' }, d.name), twice.has(d.name) ? h('span', { class: 'dv-tab-f' }, basename(parent(d.path))) : null);
      b.addEventListener('keydown', (ev) => {
        const i = t.docs.indexOf(d), n = t.docs.length, to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: n - 1 }[ev.key];
        if (ev.key === 'Delete') { ev.preventDefault(); close(d); } else if (to != null) {
          ev.preventDefault();
          closeFind(false); t.at = t.docs[(to + n) % n]; draw();
          tabs.querySelector('[aria-selected="true"]')?.focus();
        }
      });
      return h('div', { class: `dv-tab${on ? ' on' : ''}`, role: 'presentation', onauxclick: (ev) => { if (ev.button === 1) { ev.preventDefault(); close(d); } }, onmousedown: (ev) => { if (ev.button === 1) ev.preventDefault(); } },
        b, h('button', { class: 'dv-tab-x', type: 'button', tabindex: '-1', 'aria-label': `Close ${d.name}`, title: 'Close (middle click, or Delete on the tab)', onclick: () => close(d) }, icon('x')));
    }));
    const now = tabs.querySelector('.dv-tab.on');
    if (had) now?.firstChild.focus({ preventScroll: true });
    if (now) requestAnimationFrame(() => now.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
  }

  let page = null;                 // the page number's own part of the bar
  function drawBar() {
    const d = front(), c = d?.ctl;
    bar.hidden = !d || d.failed;           // a file that could not be shown says what to do itself
    page = null;
    if (!d) return;
    // Which control had the focus: the bar is drawn anew under it.
    const label = bar.contains(document.activeElement) ? document.activeElement.getAttribute('aria-label') : null;
    const left = [], right = [];
    if (c?.source) left.push(segmented('Show the file as', [['', 'Rendered'], ['1', 'Source']], c.source() ? '1' : '', (v) => { closeFind(false); d.top = null; c.setSource(!!v); c.view.addEventListener('scroll', () => { moveAsk(); }, { passive: true }); hideAsk(); drawBar(); }));
    if (c?.sheets?.length > 1) {
      const pick = createSelect('Sheet', c.sheets.map((s, i) => [String(i), s]), String(c.sheet()), { cls: 'dv-pick' });
      pick.addEventListener('change', () => { closeFind(false); d.top = null; c.setSheet(+pick.value); hideAsk(); drawBar(); });
      left.push(pick);
    }
    if (c?.pdf) {
      page = h('input', { class: 'dv-page-n', type: 'text', inputmode: 'numeric', 'aria-label': `Page, of ${c.pdf.pages}` });
      page.addEventListener('change', () => { const n = parseInt(page.value, 10); if (n) c.pdf.goTo(Math.min(Math.max(1, n), c.pdf.pages)); pageNumber(d); });
      page.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); page.blur(); c.view.focus({ preventScroll: true }); } });
      left.push(h('span', { class: 'dv-pages' }, page, h('span', null, `of ${c.pdf.pages}`)));
      const zoom = (f) => { const z = c.pdf.zoom(); c.pdf.setZoom(f === 'width' ? 'width' : Math.min(4, Math.max(0.25, (typeof z === 'number' ? z : 1) * f))); };
      left.push(h('span', { class: 'dv-zoom' }, ic('minus', 'Smaller', () => zoom(1 / 1.2)), ic('plus', 'Larger', () => zoom(1.2)), ic('fitWidth', 'Fit the width', () => zoom('width'))));
    }
    if (c?.picture) left.push(h('button', { class: 'dv-word', type: 'button', 'aria-label': 'Actual size', 'aria-pressed': String(c.full()), onclick: () => c.setFull(!c.full()) }, 'Actual size'));
    const meta = c ? [c.meta, c.file?.truncated ? 'cut' : '', !c.meta && !c.pdf && c.file?.size != null ? sizeOf(c.file.size) : ''].filter(Boolean).join(' · ') : '';
    left.push(h('span', { class: 'dv-meta', title: c?.file?.size != null ? `${d.path}\n${sizeOf(c.file.size)}` : d.path }, meta));
    if (c?.setWrap) right.push(ic('wrap', 'Wrap long lines', (ev) => { c.setWrap(!c.wrap()); ev.currentTarget.setAttribute('aria-pressed', String(c.wrap())); moveAsk(); }, { 'aria-pressed': String(c.wrap()) }));
    if (c?.find) right.push(ic('search', 'Find (Ctrl+F)', () => (finding ? closeFind() : openFind()), { 'aria-pressed': String(finding) }));
    if (c?.text) right.push(ic('copy', 'Copy the whole file', async () => toast(...(await copyText(c.text()) ? [`${d.name} copied.`] : ['Copy did not work here.', 'error']))));
    if (canShow(d)) right.push(ic('folder', 'Show in folder', () => folderOf(d)));
    clear(bar, left, h('span', { class: 'spacer' }), right);
    pageNumber(d);
    if (label) bar.querySelector(`[aria-label="${CSS.escape(label)}"], .seg.on`)?.focus({ preventScroll: true });
  }
  function pageNumber(d) { if (page && page !== document.activeElement && d.ctl?.pdf) { page.value = String(d.ctl.pdf.page()); page.style.width = `${String(d.ctl.pdf.pages).length + 2}ch`; } }

  // The server opens only a task's own folders, so the button shows only for a file right in one.
  const canShow = (d) => (o.folders?.() || []).some((f) => norm(f) === norm(parent(d.path)));
  const folderOf = (d) => post('/api/reveal', { path: parent(d.path) }).catch((e) => toast(e.message, 'error'));

  // --- the run's files, when none is in front ---

  function drawList() {
    keepPlace(); held = null; hideAsk();
    main.setAttribute('aria-label', 'Files of this run');
    main.tabIndex = -1;
    if (!sid) { clear(main); return; }
    const r = runOf(sid), id = sid;
    if (r.artifacts == null) {
      if (!main.querySelector('.dv-list')) clear(main, h('div', { class: 'dv-wait', role: 'status', 'aria-label': 'Loading' }, [40, 72, 58].map((w) => h('i', { class: 'sk-line', style: `width:${w}%` }))));
      if (r.artifactsLoading) return;
      r.artifactsLoading = true;
      get(`/api/sessions/${enc(id)}/artifacts`).then((v) => { r.artifacts = v; r.artifactsError = ''; }, (e) => { r.artifacts = []; r.artifactsError = e.message; })
        .finally(() => { r.artifactsLoading = false; if (sid === id && !front()) drawList(); });
      return;
    }
    const had = main.contains(document.activeElement) ? document.activeElement.dataset.path : null;
    const list = groups(r.artifacts, r.events), home = (o.folders?.() || [])[0] || '';
    const word = (f) => (norm(f) === norm(home) ? basename(home) || f : norm(f).startsWith(`${norm(home)}\\`) ? f.slice(home.replace(/[\\/]+$/, '').length + 1) : f);
    if (r.artifactsError) {
      clear(main, h('div', { class: 'dv-state', role: 'alert' }, icon('alert'), h('p', { class: 'dv-state-h' }, 'The files of this run could not be listed.'),
        h('div', { class: 'dv-state-acts' }, button('Try again', () => { r.artifacts = null; r.artifactsError = ''; drawList(); })), h('p', { class: 'dv-state-raw' }, r.artifactsError)));
      return;
    }
    if (!list.length) { clear(main, h('p', { class: 'dv-none' }, 'The files this run writes or changes appear here, ready to read.')); return; }
    clear(main, h('div', { class: 'dv-list' }, list.map((g) => h('section', { class: 'dv-group', 'aria-label': g.folder }, h('h3', { class: 'dv-folder', title: g.folder }, word(g.folder)),
      h('ul', null, g.files.map((a) => h('li', null, h('button', { class: 'dv-file', type: 'button', disabled: !a.exists, dataset: { path: a.path }, onclick: () => open(id, a.path) },
        icon(a.image ? 'image' : /\.(xlsx|xlsm|csv|tsv)$/i.test(a.name) ? 'table' : 'file'), h('span', { class: 'dv-file-n' }, a.name), h('span', { class: 'dv-file-s' }, a.exists ? sizeOf(a.size) : 'no longer there')))))))));
    if (had) [...main.querySelectorAll('.dv-file')].find((b) => b.dataset.path === had)?.focus({ preventScroll: true });
  }

  // --- find ---

  let typing = 0, turn = 0;
  function openFind() {
    const c = front()?.ctl;
    if (!c?.find) return false;
    const s = c.selection?.()?.text || '';
    if (s && !s.includes('\n') && s.length < 80) input.value = s;
    finding = true; find.hidden = false;
    drawBar(); input.focus(); input.select(); search();
    return true;
  }
  function closeFind(focus = true) {
    if (!finding) return;
    finding = false; find.hidden = true; count.textContent = ''; turn++;
    const c = front()?.ctl;
    if (c?.find) c.find('');
    clearFound(); drawBar();
    if (focus) c?.view.focus({ preventScroll: true });
  }
  async function search() {
    const c = front()?.ctl, mine = ++turn;
    if (!c?.find) return;
    const n = await c.find(input.value);
    if (mine === turn) said(n, c.at());
  }
  async function step(d) {
    const c = front()?.ctl, mine = ++turn;
    if (!c?.find) return;
    clearTimeout(typing);
    const n = count.dataset.q === input.value ? +count.dataset.n : await c.find(input.value);
    if (mine !== turn) return;
    const at = count.dataset.q === input.value ? await c.step(d) : c.at();
    if (mine === turn) said(n, at);
  }
  function said(n, at) {
    count.dataset.n = String(n); count.dataset.q = input.value;
    count.classList.toggle('none', !!input.value && !n);
    count.textContent = !input.value ? '' : n ? `${(at + 1).toLocaleString('en-US')} of ${n.toLocaleString('en-US')}${n >= 9999 ? '+' : ''}` : 'No match';
  }
  input.addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(search, 120); });
  input.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && !ev.isComposing) { ev.preventDefault(); step(ev.shiftKey ? -1 : 1); } });

  // --- ask cuse about a passage ---

  let pressing = false;
  const hideAsk = () => { ask.hidden = true; };
  function moveAsk() {
    const c = front()?.ctl, s = getSelection();
    if (pressing || !c?.selection || !s?.rangeCount || s.isCollapsed || !c.view.contains(s.anchorNode) || !root.isConnected || !c.selection()?.text.trim()) { hideAsk(); return; }
    const z = zoomOf(), box = main.getBoundingClientRect(), base = root.getBoundingClientRect(), r = s.getRangeAt(0);
    const first = edge(c.view, r, false), end = edge(c.view, r, true);
    if (!first || !end || end.bottom < box.top + 4 || first.top > box.bottom - 4) { hideAsk(); return; }
    ask.hidden = false;
    // Under the end of the passage; over its start when there is no room below; else at the foot of the view.
    const w = ask.offsetWidth, tall = ask.offsetHeight, most = (box.bottom - base.top) / z - tall - 12, least = (box.top - base.top) / z + 8;
    let y = (end.bottom - base.top) / z + 6;
    if (y > most) { const over = (first.top - base.top) / z - tall - 6; y = over >= least ? over : most; }
    y = Math.max(y, least);
    const x = Math.min(Math.max((end.right - base.left) / z - w / 2, 12), base.width / z - w - 20);
    ask.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
  }
  /** Where a passage starts or ends on the page: beside its first or last letter, never a whole row's box. */
  function edge(view, r, last) {
    let [n, off] = last ? [r.endContainer, r.endOffset] : [r.startContainer, r.startOffset];
    if (n.nodeType !== 3 || (last && !off)) {
      const w = document.createTreeWalker(view, NodeFilter.SHOW_TEXT);
      if (n.nodeType === 1 && n.childNodes[off]) n = n.childNodes[off];
      else if (last && n.nodeType === 1) while (n.lastChild) n = n.lastChild;
      w.currentNode = n;
      if (n.nodeType !== 3 || last) do n = last ? w.previousNode() : w.nextNode(); while (n && !n.data.trim());
      off = last ? n?.data.length : 0;
    }
    if (!n) return null;
    const one = document.createRange();
    one.setStart(n, last ? Math.max(0, off - 1) : Math.min(off, n.data.length)); one.setEnd(n, last ? off : Math.min(off + 1, n.data.length));
    return one.getClientRects()[0] || n.parentElement.getBoundingClientRect();
  }
  function askNow() {
    const d = front(), s = d?.ctl?.selection?.();
    const q = s ? quoteFor({ name: d.name, where: s.where, text: s.text }) : '';
    if (!q) return false;
    getSelection().removeAllRanges(); hideAsk();
    leave(false);
    o.quote(q);
    live.textContent = 'Put into your message.';
    return true;
  }
  document.addEventListener('selectionchange', () => { cancelAnimationFrame(tick); tick = requestAnimationFrame(() => { moveAsk(); if (getSelection()?.isCollapsed) caughtUp(); }); });
  main.addEventListener('pointerdown', (ev) => { if (ev.button === 0) { pressing = true; hideAsk(); } });
  for (const up of ['pointerup', 'pointercancel']) addEventListener(up, () => { if (pressing) { pressing = false; requestAnimationFrame(moveAsk); } }, true);

  // The view has no caret, so Shift with an arrow starts a passage at the line in sight (or the match
  // Find stands on) and lets it grow; Enter then asks about it.
  function grow(ev, c) {
    const s = getSelection();
    if (!s.rangeCount || !c.view.contains(s.anchorNode)) {
      const w = document.createTreeWalker(c.first(), NodeFilter.SHOW_TEXT);
      const top = c.view.getBoundingClientRect().top;
      let n = w.nextNode();
      for (let t = n; t; t = w.nextNode()) { const r = document.createRange(); r.selectNodeContents(t); if (t.data.trim() && r.getBoundingClientRect().bottom > top + 1) { n = t; break; } }
      if (!n) return;
      s.collapse(n, 0);
    }
    const [dir, by] = { ArrowDown: ['forward', 'line'], ArrowUp: ['backward', 'line'], ArrowRight: ['forward', ev.ctrlKey ? 'word' : 'character'], ArrowLeft: ['backward', ev.ctrlKey ? 'word' : 'character'], End: ['forward', 'lineboundary'], Home: ['backward', 'lineboundary'] }[ev.key];
    s.modify('extend', dir, by);
    const r = document.createRange(); r.setStart(s.focusNode, s.focusOffset);
    const at = r.getClientRects()[0] || edge(c.view, r, true) || c.view.getBoundingClientRect(), v = c.view.getBoundingClientRect(), z = zoomOf();
    if (at.bottom > v.bottom - 24) c.view.scrollTop += (at.bottom - v.bottom + 24) / z;
    else if (at.top < v.top + 24) c.view.scrollTop -= (v.top + 24 - at.top) / z;
  }

  root.addEventListener('keydown', (ev) => {
    const c = front()?.ctl, ctrl = ev.ctrlKey || ev.metaKey, inView = !!c?.view?.contains(ev.target);
    const done = () => { ev.preventDefault(); ev.stopPropagation(); };
    if (ev.key === 'Escape' && !ev.isComposing) {
      if (finding) { done(); closeFind(); } else if (!ask.hidden) { done(); getSelection().removeAllRanges(); c?.view.focus({ preventScroll: true }); } else if (staged) { done(); leave(); }
    } else if (ctrl && !ev.altKey && !ev.shiftKey && ev.key.toLowerCase() === 'f') { if (openFind()) done(); }
    else if (inView && ctrl && !ev.altKey && !ev.shiftKey && ev.key.toLowerCase() === 'a') { done(); const r = document.createRange(); r.selectNodeContents(c.body); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
    else if (inView && ev.shiftKey && !ev.altKey && c.selection && /^(Arrow(Up|Down|Left|Right)|Home|End)$/.test(ev.key)) { done(); grow(ev, c); }
    else if (ev.key === 'Enter' && !ctrl && !ev.altKey && !ev.shiftKey && ev.target === c?.view && !ask.hidden) { done(); askNow(); }
  });

  // Esc from anywhere else in the window (the capsule, the bar), unless something above has it first.
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && staged && !ev.defaultPrevented && state.view === 'run' && !document.querySelector('.scrim, .drawer, .sel-pop, .menu-pop, .tree-pop')) { ev.preventDefault(); leave(); }
  });

  // --- the stage ---

  function stage() {
    if (staged) return;
    o.before?.();
    const had = root.contains(document.activeElement);
    keepPlace(); held = null;
    staged = true;
    stageEl.hidden = false;
    o.ws.classList.add('doc-staged');
    o.panes.root.inert = true;           // what is under the stage takes no Tab and no key
    clear(stageEl, root);
    if (o.panes.isOpen('doc')) into(o.panes.body('doc'));
    draw();
    if (!calm()) root.animate([{ opacity: 0, transform: 'translateX(16px)' }, { opacity: 1, transform: 'none' }], spring('smooth'));
    if (had) focusMain();
  }
  /** Back beside the conversation. False when the document was not on the stage. */
  function leave(focus = true) {
    if (!staged) return false;
    const had = focus && root.contains(document.activeElement);
    keepPlace(); held = null;
    staged = false;
    stageEl.hidden = true;
    o.ws.classList.remove('doc-staged');
    o.panes.root.inert = false;
    root.remove();
    if (o.panes.isOpen('doc')) into(o.panes.body('doc'));
    if (had && !o.panes.isFolded('doc')) focusMain(); else if (had) o.home?.();
    return true;
  }

  /** The module's body (ui/panes.js draws it here); on the stage the element stays there. */
  function into(body) {
    if (staged) { if (!body.querySelector('.dv-away')) clear(body, h('p', { class: 'dv-away' }, 'Shown large. Esc brings it back here.')); return; }
    if (body.firstChild !== root) { clear(body, root); held = null; }
    // The panes were built anew around the module: the file goes back to where it was read.
    const d = front(), v = d?.ctl?.view;
    if (v && d.top && ((d.top.y && !v.scrollTop) || (d.top.x && !v.scrollLeft))) held = null;
    if (held !== d) main.replaceChildren();
    draw();
  }
  main.addEventListener('scroll', () => { const v = front()?.ctl?.view; if (v?.isConnected && v.clientHeight) front().top = { y: v.scrollTop, x: v.scrollLeft }; }, { capture: true, passive: true });

  // --- the run goes on: an open file it changed is read again ---

  const soon = new Map();          // doc -> timer
  const waiting = new Set();       // files that changed while the person held a passage of them
  function again(d) {
    clearTimeout(soon.get(d));
    soon.set(d, setTimeout(() => {
      soon.delete(d);
      if (!taskOf(d.sid).docs.includes(d)) return;
      const s = getSelection();
      if (d === front() && s && !s.isCollapsed && d.box.contains(s.anchorNode)) { waiting.add(d); return; }
      read(d, true);
    }, 250));
  }
  function caughtUp() { for (const d of waiting) { waiting.delete(d); again(d); } }
  function changed() {
    if (!sid || runOf(sid).load !== 'ready') return;
    const t = taskOf(sid), r = runOf(sid), newest = r.events.length ? r.events[r.events.length - 1].seq : -1;
    if (t.seen < 0) t.seen = newest;          // what came before the first look is in the files already
    if (newest > t.seen) {
      const fresh = r.events.filter((e) => e.seq > t.seen), paths = fresh.flatMap(touched).map(norm);
      // A command or a program does not say which files it changed: every open one is looked at again.
      const any = fresh.some((e) => e.type === 'tool' && e.changed && COMMANDS.includes(e.name));
      t.seen = newest;
      for (const d of t.docs) if (any || paths.some((p) => p === norm(d.path) || (!/^([a-z]:|\\)/.test(p) && norm(d.path).endsWith(`\\${p}`)))) again(d);
    }
    if (!t.at && r.artifacts == null && root.isConnected) drawList();
  }
  on(['events', 'changes', 'current'], changed);
  on(['undone'], () => { if (sid) { taskOf(sid).docs.forEach(again); if (!front() && root.isConnected) drawList(); } });

  return {
    open, into, leave,
    staged: () => staged,
    /** The task on screen (null: none). Another task's files, tabs and place stay as they were. */
    task(id) {
      if (id === sid) return;
      keepPlace(); held = null;
      closeFind(false); hideAsk(); leave();
      sid = id; main.replaceChildren();
      changed(); draw();
    },
    /** The module was hidden, or the layout was reset without it. */
    closed() { leave(); hideAsk(); },
    layout() { if (staged && !o.panes.isOpen('doc')) leave(); },
    /** Asked for in a window with no room to dock it: it comes on the stage. False when it is in sight. */
    unfold() { if (staged || !o.panes.isOpen('doc') || !o.panes.isFolded('doc')) return false; stage(); focusMain(); return true; },
    /** A double-click on the module's header: large, as the Screen module does. */
    large() { if (front()) stage(); },
    /** How many files are open, for the header. */
    badge: () => { const n = sid ? taskOf(sid).docs.length : 0; return n > 1 ? String(n) : ''; },
    root,
  };
}
