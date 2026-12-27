// What a person changed on a Settings page and has not saved. The page is drawn anew on every change of
// section and each time the window comes back; the blocks they were working in are kept as they are and put
// in place of the fresh ones, so nothing typed is lost. In memory only: closing cuse forgets them.
//
// A block is an element with `data-draft` (its name), else the outermost `.set-section`. It counts as changed
// while a control the person touched is still in it, or while it says `data-dirty` (with
// `data-own` only then: the block counts its changes itself). Under `data-saves` a
// change is saved at once, so nothing there waits.
import { h, button } from '../dom.js';

const each = (node, fn) => { for (const c of node.children || []) { if (fn(c) !== false) each(c, fn); } };
const isSection = (n) => !!n.classList?.contains('set-section');
const title = (n) => [...n.children].find((c) => c.tagName === 'H2')?.textContent || '';

export function createDrafts(redraw) {
  const touched = new WeakSet();
  const held = new Map();                          // "section/block" -> the block, in no page now
  let pressed = null;                              // the block of the latest press: what a save saves

  function blockOf(node) {
    let outer = null;
    for (let n = node; n; n = n.parentNode) {
      if (n.dataset?.saves != null) return null;
      if (n.dataset?.draft) return n;
      if (isSection(n)) outer = n;
    }
    return outer;
  }
  const isDirty = (block) => {
    let yes = block.dataset.dirty === '1';
    each(block, (n) => {
      if (yes || n.dataset?.draft) return false;   // a named block inside speaks for itself
      yes = touched.has(n);
      return true;
    });
    return yes;
  };
  /** Every block of a page: [name, element]. */
  function blocks(page) {
    const out = [], seen = new Map();
    each(page, (n) => {
      const name = n.dataset?.draft || (isSection(n) && blockOf(n) === n ? `${title(n)}#` : '');
      if (!name) return;
      const i = seen.get(name) || 0;
      seen.set(name, i + 1);
      out.push([`${name}${i || ''}`, n]);
    });
    return out;
  }
  function clean(block) {
    if (!block) return;
    delete block.dataset.dirty;
    const notes = [];
    each(block, (n) => {
      if (n.dataset?.draft) return false;
      touched.delete(n);
      if (n.classList?.contains('draft-note')) notes.push(n);
      return true;
    });
    notes.forEach((n) => n.remove());
    for (const [k, b] of held) if (b === block) held.delete(k);
  }
  const note = (block) => h('p', { class: 'small muted draft-note' }, 'Not saved yet. ',
    button('Discard', () => { clean(block); redraw(); }, { kind: 'link' }));

  return {
    /** The person changed `control` (called for every input and change under Settings). */
    touch(control) {
      const b = control?.dataset?.nodraft == null ? blockOf(control) : null;
      if (b && b.dataset.own == null) touched.add(control);
    },
    /** The person changed something that is no control: a rule removed, a limit reset. */
    mark(node, on = true) { const b = blockOf(node); if (b) { if (on) b.dataset.dirty = '1'; else delete b.dataset.dirty; } },
    press(node) { pressed = blockOf(node); },
    /** Call before a save. What it returns, called once the save went through, forgets that block's edits. */
    saving(node = null) { const block = node ? blockOf(node) : pressed; return () => clean(block); },
    dirty: (page) => blocks(page).some(([, b]) => isDirty(b)),
    /** Is `node` in a block that waits off the page? What it started (a poll) goes on. */
    keeps: (node) => [...held.values()].some((b) => b.contains(node)),
    /** Names of the blocks that wait for `section`, those beginning with `start`. */
    waiting: (section, start = '') => [...held.keys()].filter((k) => k.startsWith(`${section}/${start}`)).map((k) => k.slice(section.length + 1)),
    /** `page` of `section` is about to go: its changed blocks are kept. */
    hold(section, page) {
      const kept = [];
      for (const [name, b] of blocks(page)) {
        if (!isDirty(b) || kept.some((k) => k.contains(b))) continue;
        kept.push(b);
        held.set(`${section}/${name}`, b);
      }
    },
    /** Puts the kept blocks of `section` in the places of the fresh ones in `page`; the rest wait on. */
    place(section, page) {
      for (const [name, fresh] of blocks(page)) {
        const key = `${section}/${name}`, mine = held.get(key);
        if (!mine) continue;
        held.delete(key);
        fresh.replaceWith(mine);
        if (mine.dataset.dirty !== '1' && !mine.querySelector('.draft-note')) mine.append(note(mine));
      }
    },
  };
}

/** Follows what the person changes and presses under `root`. */
export function watchDrafts(root, drafts) {
  for (const k of ['input', 'change']) root.addEventListener(k, (ev) => drafts.touch(ev.target), true);
  root.addEventListener('click', (ev) => {
    const seg = ev.target.closest?.('.seg');
    if (seg) drafts.touch(seg);
    drafts.press(ev.target);
  }, true);
}
