// Step groups in the conversation (docs/designs/app-v4.md, section 4; the target is the "running",
// "failed" and "long" states of dev/reference.html). Closed, a group is one mono line:
// "› 8 steps · checked network adapters · 1m 7s". Opened, each step is one mono row: the verb (or
// "$"), the target and a short result at the right. A gate decision is a small tag on its row.
// Past steps are grey; only the live one is bright. A long group draws its last rows and says how
// many are earlier ("Show all"), so a 600-step run stays fast.
import { h, button, clip, prose } from '../dom.js';
import { summarize, noteText, ANSWER } from '../summary.js';
import { shortTime } from './capsule.js';
import { rewindTo, timeOf } from './run.js';

const TAIL = 40;                   // rows drawn at once in a long group; the rest on request

// The verb of a tool, by its name. A tool this table does not know shows its own name without the
// family prefix ("app_click" -> "click").
const VERB = {
  browser_open: 'open', browser_click: 'click', browser_fill: 'type', browser_fill_form: 'type', browser_select: 'choose',
  browser_read: 'read', browser_scroll: 'scroll', browser_key: 'press', browser_find: 'find', browser_tabs: 'tabs',
  web_fetch: 'fetch', web_search: 'search', web_crawl: 'crawl', web_extract: 'extract', download: 'get',
  read_file: 'read', write_file: 'write', edit_file: 'edit', move_file: 'move', list_dir: 'list', find_files: 'find', search_text: 'search',
  note: 'note', ask_user: 'ask', wait: 'wait', delegate: 'delegate', screenshot: 'look', look: 'look', remember: 'save',
};
const isShell = (name) => /^(shell|bash)_/.test(String(name || ''));
export const verbOf = (name) => (isShell(name) ? '$' : VERB[name] || String(name || 'step').replace(/^(browser|app|web|file|window)_/, '').replace(/_/g, ' '));

const commandOf = (args) => (typeof args?.command === 'string' && args.command.trim() ? args.command : typeof args?.cmd === 'string' && args.cmd.trim() ? args.cmd : '');
const lowerFirst = (s) => s.replace(/^[A-Z](?![A-Z])/, (c) => c.toLowerCase());

/** The target of a tool step: the command, the path, the page, what was typed (the sentence minus its verb). */
export function targetOf(name, args, content, data) {
  const cmd = commandOf(args);
  if (isShell(name) && cmd) return cmd.split('\n')[0];
  const s = summarize(name, args, content, data);
  if (s.detail) return s.detail;
  return s.text.replace(/^\S+\s+/, '') || s.text;
}

/** A tool step as a phrase for the closed line ("read stats.py", "ran python test_stats.py"). */
function phrase(e) {
  const cmd = commandOf(e.args);
  if (isShell(e.name) && cmd) return `ran ${clip(cmd.split('\n')[0], 40)}`;
  return lowerFirst(summarize(e.name, e.args, e.content, e.data).text);
}

// The gate's decision as a small tag on the row it concerns.
const GATE_WORD = { once: 'allowed once', session: 'allowed this run', always: 'always allowed', no: 'not allowed' };
function gateTag(a, pending) {
  if (a.verdict === 'deny') return { text: 'blocked', cls: 'bad' };
  if (a.answer) return { text: GATE_WORD[a.answer] || (ANSWER[a.answer] || a.answer).toLowerCase(), cls: a.answer === 'no' ? 'bad' : '' };
  if (a.verdict === 'ask') return pending ? { text: 'asks you', cls: 'needs' } : { text: 'asked', cls: '' };
  return null;
}

const secs = (s) => (s == null || s < 0.05 ? '' : `${s < 10 ? s.toFixed(1) : Math.round(s)}s`);
function exitOf(e) {
  if (typeof e.data?.exit === 'number') return e.data.exit;
  const m = /^\s*(?:<data[^>]*>\s*)?exit (\d+)/i.exec(typeof e.content === 'string' ? e.content : '');
  return m ? Number(m[1]) : null;
}

/** The result at the right of a row: what went wrong, else how long it took. */
function resultOf(e) {
  const x = isShell(e.name) ? exitOf(e) : null;
  if (x) return { text: `exit ${x}`, cls: 'bad' };
  if (e.ok === false) return { text: 'failed', cls: 'bad' };
  return { text: secs(e.seconds), cls: '' };
}

function row({ v, c, title, tag, r, now, onClick, cls = '' }) {
  const cell = onClick
    ? h('button', { class: 'c', type: 'button', title: title || c, onclick: onClick }, c)
    : h('span', { class: 'c', title: title || c }, c);
  return h('div', { class: `srow${now ? ' now' : ''}${cls ? ` ${cls}` : ''}` },
    h('span', { class: 'v' }, v), cell,
    h('span', { class: 'r' },
      tag ? h('span', { class: `tag${tag.cls ? ` ${tag.cls}` : ''}` }, tag.text) : null,
      now ? h('span', { class: 'fdot run', 'aria-label': 'Working on this' }) : r?.text ? h('span', { class: r.cls || '' }, r.text) : null));
}

/**
 * The rows of a run of events. `tagFor` joins a gate decision to the step that follows it.
 * Returns an array of elements; `last` marks which row is the live one.
 */
export function rowsFor(events, { sid, inspect, pending = 0, asks = [] }) {
  const out = [];
  let gate = null;               // an answered approval waits here for its tool step
  // The question is logged, then its answer: the answered one replaces the open one for the same tool.
  const answered = new Set();
  events.forEach((e, i) => {
    if (e.type !== 'approval' || e.answer) return;
    for (let j = i + 1; j < events.length; j++) {
      const n = events[j];
      if (n.type === 'tool' && n.name === e.tool) break;
      if (n.type === 'approval' && n.tool === e.tool && n.answer) { answered.add(e); break; }
    }
  });
  for (const e of events) {
    if (e.type === 'approval') {
      if (e.verdict === 'allow' || answered.has(e)) continue;
      const tag = gateTag(e, pending > 0);
      if (!tag) continue;
      gate = { e, tag };
      // A refusal or an open question has no step after it: its own row. An answered one joins its tool.
      if (e.verdict === 'deny' || !e.answer) {
        const q = asks.find((x) => x.tool === e.tool);
        const cmd = commandOf(e.args) || commandOf(q?.args);
        out.push({ el: row({ v: verbOf(e.tool), c: cmd || q?.what || e.reason || String(e.tool || '').replace(/_/g, ' '), tag, title: e.reason }), tool: false });
        gate = null;
      }
      continue;
    }
    if (e.type === 'tool') {
      if (e.name === 'update_plan' || e.name === 'finish') continue;
      const tag = gate && gate.e.tool === e.name ? gate.tag : null;
      gate = null;
      const c = targetOf(e.name, e.args, e.content, e.data);
      out.push({ el: row({ v: verbOf(e.name), c, tag, r: resultOf(e), onClick: inspect ? () => inspect(e.seq) : null, title: `${c}\nInspect in Technical` }), tool: true, e });
      const diff = e.ok !== false && e.data?.diff;
      if (diff && Array.isArray(diff.rows) && diff.rows.length) out.push({ el: diffBlock(diff), tool: false });
      continue;
    }
    if (e.type === 'assistant') {
      const text = (e.message?.content || '').trim();
      if (text) out.push({ el: h('div', { class: 'srow say' }, h('span', { class: 'c' }, prose(text))), tool: false });
      continue;
    }
    if (e.type === 'checkpoint') {
      out.push({ el: h('div', { class: 'srow' }, h('span', { class: 'v' }, 'mark'), h('span', { class: 'c' }, e.label || 'Checkpoint'),
        h('span', { class: 'r' }, button('Rewind here', () => rewindTo(sid, e), { kind: 'quiet small rewind' }))), tool: false });
      continue;
    }
    if (e.type === 'verify' && e.ok) continue;
    if (['mode', 'verify', 'retry', 'compaction', 'compaction_short', 'project_settings'].includes(e.type)) {
      out.push({ el: row({ v: 'note', c: noteText(e.type === 'project_settings' ? { type: e.type, note: e.note } : e), r: { text: timeOf(e) } }), tool: false });
      continue;
    }
    if (e.type === 'pause') { out.push({ el: row({ v: 'note', c: e.on ? 'Paused by you' : 'Resumed' }), tool: false }); continue; }
    if (e.type === 'fork') { out.push({ el: row({ v: 'note', c: 'Rewound to here from an earlier task.' }), tool: false }); }
  }
  return out;
}

const DIFF_SHOWN = 12;             // rows of a diff before "Show N more lines"

/** A file change as rows (prompt-diffs-screens.md, 5): line numbers, the sign, red or green rows. */
export function diffBlock(diff, all = false) {
  const rows = diff.rows || [];
  const shown = all ? rows : rows.slice(0, DIFF_SHOWN);
  const left = rows.length - shown.length + (diff.more || 0);
  const box = h('div', { class: 'sdiff', role: 'group', 'aria-label': `Changed: ${diff.added || 0} lines added, ${diff.removed || 0} removed` },
    h('div', { class: 'sdiff-head' }, h('span', { class: 'add' }, `+${diff.added || 0}`), diff.removed ? h('span', { class: 'del' }, `−${diff.removed}`) : null,
      diff.new ? h('span', { class: 'muted' }, 'new file') : null),
    h('div', { class: 'sdiff-rows mono' }, shown.map(([kind, a, b, text]) => kind === '…'
      ? h('div', { class: 'sdiff-row gap' }, h('span', { class: 'n' }, '⋯'), h('span', { class: 's' }), h('span', { class: 't' }))
      : h('div', { class: `sdiff-row${kind === '+' ? ' add' : kind === '-' ? ' del' : ''}` },
        h('span', { class: 'n' }, String((kind === '-' ? a : b) ?? '')), h('span', { class: 's' }, kind === ' ' ? '' : kind), h('span', { class: 't' }, text)))));
  if (left > 0) {
    const more = rows.length > shown.length
      ? button(`Show ${left} more line${left === 1 ? '' : 's'}`, () => box.replaceWith(diffBlock(diff, true)), { kind: 'quiet small' })
      : h('span', { class: 'muted small' }, `${left} more line${left === 1 ? '' : 's'}`);
    box.append(h('div', { class: 'sdiff-foot' }, more));
  }
  return box;
}

/**
 * One group of steps. `o`: { sid, events (core, no leading or trailing words), open, onToggle, all, onAll,
 * live (the group the agent is in), stream (the tool being called now, not logged yet), pending, inspect }.
 */
export function stepsGroup(o) {
  const { events } = o;
  const tools = events.filter((e) => e.type === 'tool' && e.name !== 'update_plan' && e.name !== 'finish');
  const failed = tools.filter((e) => e.ok === false).length;
  const distinct = [...new Set(tools.map(phrase))];
  const said = distinct.slice(-2).map((x) => clip(x, 34)).join(', ');
  const first = events[0], last = events[events.length - 1];
  const span = first?.t != null && last?.t != null ? last.t - first.t : tools.reduce((a, e) => a + (e.seconds || 0), 0);
  const list = h('div', { class: 'srows' });
  let all = o.all;
  const fill = () => {
    list.replaceChildren();
    const rows = rowsFor(events, { sid: o.sid, inspect: o.inspect, pending: o.pending, asks: o.asks });
    const hide = all ? 0 : Math.max(0, rows.length - TAIL);
    // The earlier rows are counted in steps, not rows.
    if (hide) {
      const hidden = rows.slice(0, hide).filter((x) => x.tool).length;
      list.append(h('div', { class: 'srow earlier' }, `${hidden} earlier step${hidden === 1 ? '' : 's'} · `,
        h('button', { class: 'link', type: 'button', onclick: () => { all = true; o.onAll?.(); fill(); } }, 'Show all')));
    }
    const shown = rows.slice(hide);
    if (o.stream) shown.push({ el: row({ v: verbOf(o.stream), c: '…', now: true }), tool: false, ghost: true });
    else if (o.live) { const i = shown.map((x) => x.tool).lastIndexOf(true); if (i >= 0) shown[i].el.classList.add('now'), shown[i].el.querySelector('.r').append(h('span', { class: 'fdot run', 'aria-label': 'Working on this' })); }
    // A live step shows the breathing dot, not its time.
    for (const x of shown) { if (x.el.classList.contains('now')) x.el.querySelectorAll('.r > span:not(.tag):not(.fdot)').forEach((n) => n.remove()); list.append(x.el); }
  };
  const d = h('details', { class: `grp${failed ? ' has-bad' : ''}`, open: !!o.open },
    h('summary', { class: 'grp-head' },
      h('span', { class: 'chev', 'aria-hidden': 'true' }, '›'),
      h('span', { class: 'gl' },
        `${tools.length} step${tools.length === 1 ? '' : 's'}`,
        failed ? [' ', h('span', { class: 'sep' }, '·'), ' ', h('span', { class: 'bad' }, `${failed} failed`)] : null,
        said ? [' ', h('span', { class: 'sep' }, '·'), ' ', h('span', { class: 'said' }, said)] : null,
        span > 0.5 ? [' ', h('span', { class: 'sep' }, '·'), ' ', shortTime(span)] : null)),
    list);
  if (o.open) fill();
  d.addEventListener('toggle', () => { o.onToggle?.(d.open); if (d.open) fill(); });
  return d;
}

/** A line of the agent's words between steps (it said it, then did it). */
export const noteLine = (text) => h('p', { class: 'note' }, prose(text));
