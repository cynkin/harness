// The background strip (docs/designs/side-chats-forks-tasks.md, part 4): directly above the composer,
// one chip per running board task and process, read from the same rows as the Background module
// (modules.js bgRows). A chip opens Background at its row; × stops it. An ended row stays 5 s as
// done or failed, then leaves; the strip is hidden when nothing is there.
import { h, clip } from '../dom.js';
import { icon } from '../icons.js';
import { bgRows } from './modules.js';
import { run as runOf } from '../store.js';
import { toast } from '../app.js';

const LINGER = 5000;
const MAX = 2;
const seenLive = new Set();       // sid:key of rows seen running, so an old finished row never shows
const endedAt = new Map();        // sid:key -> when the row was first seen ended

export function createStrip({ sid, open, stopped }) {
  const root = h('div', { class: 'bg-strip', role: 'group', 'aria-label': 'Running in the background', hidden: true });
  let sig = '';

  function chips() {
    const id = sid();
    if (!id || runOf(id).load !== 'ready' || !Array.isArray(runOf(id).tasks)) return [];
    const now = Date.now();
    const out = [];
    for (const x of bgRows(id)) {
      const k = `${id}:${x.key}`;
      if (x.live) { seenLive.add(k); endedAt.delete(k); out.push(x); continue; }
      if (!seenLive.has(k)) continue;
      if (!endedAt.has(k)) endedAt.set(k, now);
      if (now - endedAt.get(k) < LINGER) out.push(x);
    }
    return out;
  }

  const word = (x) => (x.live ? x.value : x.dot === 'bad' || x.value === 'failed' ? 'failed' : x.value === 'cancelled' || x.value === 'stopped' ? 'stopped' : 'done');

  function update() {
    const id = sid();
    const rows = chips();
    root.hidden = !rows.length;
    const next = rows.map((x) => `${x.key}|${x.live}|${x.dot}`).join(',');
    // Two chips fit the column: an ended one always keeps its slot for its 5 s; the rest of the
    // running ones are "+N more", which opens Background.
    const ended = rows.filter((x) => !x.live).slice(0, 1), live = rows.filter((x) => x.live);
    const keep = live.slice(0, MAX - ended.length);
    const extra = live.length - keep.length;
    rows.splice(0, rows.length, ...keep, ...ended);
    if (next === sig) {      // same chips: only the times change, in place
      for (const x of rows) { const v = root.querySelector(`[data-key="${CSS.escape(x.key)}"] .chip-val`); if (v && v.textContent !== word(x)) v.textContent = word(x); }
      return;
    }
    sig = next;
    root.replaceChildren(...[...rows.map((x) => {
      const title = x.task ? (x.task.title || x.name) : x.name;
      const ended = !x.live;
      const kill = x.stop ? h('button', {
        class: 'chip-x', type: 'button', 'aria-label': `Stop ${title}`, title: 'Stop',
        onclick: async (ev) => {
          ev.stopPropagation();
          const btn = ev.currentTarget; btn.disabled = true;
          try { toast(await x.stop()); stopped?.(x); } catch (e) { toast(e.message, 'error'); btn.disabled = false; }
        },
      }, icon('x')) : null;
      return h('div', { class: `chip${ended ? ' ended' : ''}${x.dot === 'bad' ? ' bad' : ''}`, role: 'group', dataset: { key: x.key } },
        h('button', { class: 'chip-main', type: 'button', title: `${x.name}\n${x.tip || ''}`, onclick: () => open(id, x),
          'aria-label': `${title}, ${word(x)}. Open Background` },
        ended && x.dot !== 'bad' ? icon(word(x) === 'done' ? 'check' : 'x', 'chip-ok') : h('span', { class: `fdot ${x.live ? (x.dot || 'run') : x.dot}`, 'aria-hidden': 'true' }),
        h('span', { class: 'chip-name' }, clip(title, 28)),
        h('span', { class: 'chip-val num' }, word(x))),
      kill);
    }), extra ? h('button', { class: 'chip-more', type: 'button', onclick: () => open(id, null) }, `+${extra} more`) : null].filter(Boolean));
  }

  return { root, update };
}
