// Forks of one task (docs/designs/side-chats-forks-tasks.md, part 3): the family is fetched once per
// opened task (GET /api/sessions/{sid}/family), the `‹ 2/3 ›` switcher sits on the prompt where the
// siblings part, and the Tree popover lists every member as an indented link.
import { h, clip, toMs } from '../dom.js';
import { icon } from '../icons.js';
import { run as runOf } from '../store.js';
import { get, enc } from '../api.js';
import { place, layer, onOutside } from '../ui/pop.js';

const loading = new Set();

/** Fetch the family of a task (once, unless `force`); `again` runs when it has arrived. */
export async function loadFamily(sid, again, force = false) {
  const r = runOf(sid);
  if ((r.family && !force) || loading.has(sid)) return;
  loading.add(sid);
  try { r.family = await get(`/api/sessions/${enc(sid)}/family`); } catch { r.family = r.family || { current: sid, nodes: [] }; }
  loading.delete(sid);
  again?.();
}

export const familyCount = (sid) => runOf(sid).family?.nodes?.length || 0;

/**
 * The prompts of this task where siblings part: event seq -> { list, index }. The siblings are
 * the parent plus every fork cut at the same `at`, in the order they started.
 */
export function forkPoints(sid) {
  const nodes = runOf(sid).family?.nodes || [];
  const by = new Map(nodes.map((n) => [n.id, n]));
  const out = new Map();
  const groups = new Map();                       // "parent|at" -> the forks cut there
  for (const n of nodes) if (n.parent && n.at != null && by.has(n.parent)) {
    const k = `${n.parent}|${n.at}`;
    groups.set(k, [...(groups.get(k) || []), n]);
  }
  for (const [k, kids] of groups) {
    const parent = by.get(k.split('|')[0]);
    const list = [parent, ...kids].sort((a, b) => toMs(a.started) - toMs(b.started));
    const index = list.findIndex((n) => n.id === sid);
    if (index >= 0) out.set(kids[0].at, { list, index });
  }
  return out;
}

/** `‹ 2/3 ›`: the arrows open the neighbour in place; `go(node)` does it. */
export function switcher(point, go) {
  const { list, index } = point;
  const step = (d, label) => h('button', {
    class: 'fork-arrow', type: 'button', 'aria-label': label, title: label, disabled: index + d < 0 || index + d >= list.length,
    onclick: () => go(list[index + d]),
  }, d < 0 ? '‹' : '›');
  return h('div', { class: 'fork-sw', role: 'group', 'aria-label': `Branch ${index + 1} of ${list.length} from this prompt` },
    step(-1, 'The previous branch'), h('span', { class: 'fork-n num' }, `${index + 1}/${list.length}`), step(1, 'The next branch'));
}

const WORDS = { running: 'running', waiting: 'needs you', paused: 'paused', done: 'done', stopped: 'stopped', failed: 'failed', error: 'failed', gave_up: 'gave up' };

/** The Tree popover: the family as indented links under `anchor`; the open one is marked. */
export function openTree(anchor, sid, go) {
  const nodes = runOf(sid).family?.nodes || [];
  const kids = new Map();
  for (const n of nodes) kids.set(n.parent || '', [...(kids.get(n.parent || '') || []), n]);
  for (const l of kids.values()) l.sort((a, b) => toMs(a.started) - toMs(b.started));
  const ids = new Set(nodes.map((n) => n.id));
  const rows = [];
  const walk = (n, depth) => { rows.push([n, depth]); for (const c of kids.get(n.id) || []) walk(c, depth + 1); };
  for (const n of nodes) if (!n.parent || !ids.has(n.parent)) walk(n, 0);
  let stop = null;
  const close = (focus = true) => { stop?.(); pop.remove(); if (focus && anchor.isConnected) anchor.focus({ preventScroll: true }); };
  const items = rows.map(([n, depth]) => {
    const here = n.id === sid;
    const text = clip(String(n.last || n.first || n.id).split('\n')[0], 54);
    return h('button', {
      class: `tree-row${here ? ' here' : ''}`, type: 'button', role: 'listitem', style: `padding-left:${8 + depth * 16}px`,
      'aria-current': here ? 'true' : null,
      onclick: () => { close(false); if (!here) go(n); },
    }, h('span', { class: 'tree-mark', 'aria-hidden': 'true' }, here ? icon('check') : null),
    h('span', { class: 'tree-text' }, text), h('span', { class: 'tree-state' }, WORDS[n.status] || n.status || ''));
  });
  const pop = h('div', { class: 'tree-pop', role: 'dialog', 'aria-label': 'Branches of this task' },
    h('p', { class: 'tree-head' }, 'Branches of this task'),
    nodes.length > 1 ? h('div', { role: 'list' }, items) : h('p', { class: 'tree-none' }, 'This task has no branches yet. Branch from a prompt to make one.'));
  pop.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') { ev.stopPropagation(); close(); return; }
    const all = [...pop.querySelectorAll('.tree-row')], i = all.indexOf(document.activeElement);
    const to = { ArrowDown: i + 1, ArrowUp: i - 1 }[ev.key];
    if (to != null && all.length) { ev.preventDefault(); all[(to + all.length) % all.length].focus(); }
  });
  layer().append(pop);
  place(pop, anchor, { side: 'bottom', align: 'start' });
  (pop.querySelector('.tree-row.here') || pop.querySelector('.tree-row'))?.focus({ preventScroll: true });
  stop = onOutside([pop, anchor], () => close(false));
}
