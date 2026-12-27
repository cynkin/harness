// The side chat (docs/designs/side-chats-forks-tasks.md, part 1): a small panel over the thread's
// right edge with its own input and this task's asides. An aside is a model call with no tools over
// the task's messages; its answer is kept beside the log, never in it, so the run is untouched.
import { h, clear, money } from '../dom.js';
import { icon } from '../icons.js';
import { run as runOf } from '../store.js';
import { get, post, enc } from '../api.js';

export function createAside({ sid }) {
  const list = h('div', { class: 'aside-list', role: 'log', 'aria-label': 'Side chat answers', 'aria-live': 'polite' });
  const input = h('textarea', { class: 'aside-input', rows: 1, placeholder: 'Ask about this conversation', 'aria-label': 'Ask the side chat' });
  const err = h('p', { class: 'aside-err', role: 'alert', hidden: true });
  const send = h('button', { class: 'aside-send', type: 'button', 'aria-label': 'Ask', title: 'Ask (Enter)' }, icon('arrowUp'));
  const closeBtn = h('button', { class: 'aside-x', type: 'button', 'aria-label': 'Close the side chat', title: 'Close (Esc)' }, icon('x'));
  const root = h('section', { class: 'aside', role: 'dialog', 'aria-label': 'Side chat', hidden: true },
    h('header', { class: 'aside-head' }, h('h2', null, 'Side chat'), closeBtn),
    h('p', { class: 'aside-note' }, 'Answers from this conversation only. It has no tools and does not change the task.'),
    list, err,
    h('div', { class: 'aside-box' }, input, send));
  let opened = null, busy = null, loadedFor = null;     // busy: the question being answered

  const rows = () => (sid() ? runOf(sid()).asides || [] : []);
  function draw() {
    const items = rows().flatMap((a) => [
      h('p', { class: 'aside-q' }, a.question),
      h('div', { class: 'aside-a' }, h('p', null, a.text), a.cost != null ? h('span', { class: 'aside-meta num' }, money(a.cost)) : null),
    ]);
    if (busy) items.push(h('p', { class: 'aside-q' }, busy), h('p', { class: 'aside-wait' }, 'Reading the conversation'));
    clear(list, items.length ? items : h('p', { class: 'aside-empty' }, 'Your questions and the answers appear here. They are not added to the task.'));
    list.scrollTop = list.scrollHeight;
  }

  async function load() {
    const id = sid();
    if (!id || loadedFor === id) return;
    loadedFor = id;
    const r = runOf(id);
    try { r.asides = await get(`/api/sessions/${enc(id)}/aside`); } catch { r.asides = r.asides || []; }
    if (sid() === id) draw();
  }

  async function ask() {
    const q = input.value.trim();
    const id = sid();
    if (!q || busy || !id) { input.focus(); return; }
    busy = q; err.hidden = true; input.value = ''; fit(); draw(); send.disabled = true;
    try {
      const a = await post(`/api/sessions/${enc(id)}/aside`, { question: q });
      const r = runOf(id);
      r.asides = [...(r.asides || []), { question: q, ...a }];
    } catch (e) {
      input.value = q; fit();
      err.textContent = String(e.message || 'The side chat could not answer.').split('\n')[0]; err.hidden = false;
    }
    busy = null; send.disabled = false;
    if (sid() === id) draw();
    if (opened) input.focus();
  }

  const fit = () => { input.style.height = 'auto'; input.style.height = `${Math.min(input.scrollHeight, 96)}px`; };
  input.addEventListener('input', fit);
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); ask(); }
  });
  send.addEventListener('click', ask);
  root.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(); } });
  closeBtn.addEventListener('click', () => close());

  function open() {
    if (!sid()) return;
    opened = document.activeElement;
    root.hidden = false; err.hidden = true;
    load().then(draw); draw();
    requestAnimationFrame(() => input.focus());
  }
  function close() {
    if (root.hidden) return;
    root.hidden = true;
    const back = opened; opened = null;
    if (back?.isConnected) back.focus({ preventScroll: true });
  }
  return {
    root, open, close,
    toggle: () => (root.hidden ? open() : close()),
    isOpen: () => !root.hidden,
    // Another task is now shown: its own asides.
    sync() { loadedFor = null; busy = null; err.hidden = true; if (!root.hidden) { load(); } draw(); },
  };
}
