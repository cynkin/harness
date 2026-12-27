// Activity (level 2, internal notes): what the agent did, in plain words, grouped by turn.
// Raw arguments, results and timings are one click away in Technical ("Inspect").
import { h, button, clip, prose, isLive, STATUS } from '../dom.js';
import { icon } from '../icons.js';
import { set, run as runOf, currentSession } from '../store.js';
import { summarize, noteText, ANSWER } from '../summary.js';
import { rewindTo, timeOf, firstLine } from './run.js';

const PAGE = 300;                  // rows drawn at once; earlier ones on request

/** The activity list of one run. sync() draws what arrived since; onInspect(seq) opens Technical. */
export function createActivity(sid, { onInspect }) {
  const r = runOf(sid);
  const root = h('div', { class: 'act' });
  const more = h('div', { class: 'more-slot' });
  const list = h('ol', { class: 'act-list', role: 'log', 'aria-label': 'What the agent did' });
  root.append(more, list);
  let first = Math.max(0, r.events.length - PAGE);
  let done = first;
  let turn = 0;
  for (let i = 0; i < first; i++) if (isTurnStart(r.events[i])) turn++;

  function drawMore() {
    more.replaceChildren();
    if (first > 0) more.append(h('button', { class: 'more', type: 'button', onclick: earlier }, `Show ${Math.min(PAGE, first)} earlier entries (${first} hidden)`));
  }
  function earlier() {
    const from = Math.max(0, first - PAGE);
    let t = 0;
    for (let i = 0; i < from; i++) if (isTurnStart(r.events[i])) t++;
    const frag = document.createDocumentFragment();
    const ctx = { turn: t };
    for (let i = from; i < first; i++) { const row = rowFor(r.events[i], ctx); if (row) frag.append(row); }
    list.prepend(frag);
    first = from;
    drawMore();
  }
  function rowFor(e, ctx) {
    if (isTurnStart(e)) ctx.turn++;
    return entry(e, ctx, sid, onInspect);
  }
  const handle = {
    root,
    /** Appends rows for new events; returns the number added. */
    sync() {
      if (r.load !== 'ready') return 0;
      const frag = document.createDocumentFragment();
      const ctx = { turn };
      let n = 0;
      for (; done < r.events.length; done++) { const row = rowFor(r.events[done], ctx); if (row) { frag.append(row); n++; } }
      turn = ctx.turn;
      list.append(frag);
      handle.syncRewind();
      return n;
    },
    syncRewind() {
      const live = isLive(r.status || currentSession()?.status);
      list.querySelectorAll('.rewind').forEach((b) => { b.hidden = live; });
    },
  };
  drawMore();
  handle.sync();
  return handle;
}

const isTurnStart = (e) => e.type === 'start' || (e.type === 'user' && e.follow_up);

// A command row's disclosure: collapsed by default; open, the exact command (wrapped, with
// Copy) and, once it has run, its output.
const commandOf = (args) => (typeof args?.command === 'string' && args.command.trim() ? args.command : typeof args?.cmd === 'string' && args.cmd.trim() ? args.cmd : '');
function disclose(cmd, output) {
  const out = String(output || '').trim();
  const copy = h('button', { class: 'link small', type: 'button', onclick: async (ev) => {
    ev.stopPropagation();
    try { await navigator.clipboard.writeText(cmd); ev.currentTarget.textContent = 'Copied'; } catch { ev.currentTarget.textContent = 'Copy failed'; }
  } }, 'Copy');
  const panel = h('div', { class: 'act-cmd', hidden: true },
    h('div', { class: 'act-cmd-head' }, h('span', { class: 'small muted' }, 'Command'), copy),
    h('pre', { class: 'mono code act-cmd-text' }, cmd),
    out ? h('div', { class: 'act-cmd-head' }, h('span', { class: 'small muted' }, 'Output')) : null,
    out ? h('pre', { class: 'mono code act-cmd-out' }, out.length > 6000 ? `${out.slice(0, 6000)}\n…` : out) : null);
  const toggle = h('button', { class: 'act-cmd-toggle', type: 'button', 'aria-expanded': 'false', title: 'Show the exact command', onclick: () => {
    panel.hidden = !panel.hidden; toggle.setAttribute('aria-expanded', String(!panel.hidden));
  } }, h('span', { class: 'mono ell' }, cmd.split('\n')[0]), icon('chevronDown'));
  return { toggle, panel };
}

function entry(e, ctx, sid, onInspect) {
  switch (e.type) {
    case 'start':
      return turnHead(1, e.goal || '', null, e);
    case 'user':
      if (e.seq <= 3 && /^Goal: /.test(e.content || '')) return null;   // the goal itself, shown as turn 1
      if (e.follow_up) return turnHead(e.turn || ctx.turn, e.request || e.content || '', e.effort, e);
      return h('li', { class: 'act-you' }, h('span', { class: 'act-who' }, 'You'), h('div', { class: 'act-you-text' }, e.content || ''), h('span', { class: 'act-time' }, timeOf(e)));
    case 'assistant': {
      const text = (e.message?.content || '').trim();
      return text ? h('li', { class: 'act-say' }, h('span', { class: 'act-who' }, 'cuse'), h('div', { class: 'act-say-text' }, prose(text))) : null;
    }
    case 'tool': {
      if (e.name === 'finish') return null;
      const s = summarize(e.name, e.args, e.content, e.data);
      const failed = e.ok === false;
      const cmd = commandOf(e.args);
      const more = cmd ? disclose(cmd, e.content) : null;
      return h('li', { class: `act-do${failed ? ' failed' : ''}${e.name === 'update_plan' ? ' quiet' : ''}${more ? ' has-cmd' : ''}` },
        h('span', { class: 'act-icon' }, icon(failed ? 'alert' : s.icon)),
        h('span', { class: 'act-text' }, h('span', null, s.text), s.detail && !cmd ? h('span', { class: 'act-detail mono' }, s.detail) : null, more ? more.toggle : null),
        failed ? h('span', { class: 'act-flag bad' }, 'Failed') : e.changed === false ? h('span', { class: 'act-flag' }, 'No change') : null,
        h('span', { class: 'act-time' }, timeOf(e)),
        h('button', { class: 'act-inspect', type: 'button', 'aria-label': `Inspect: ${s.text}`, title: 'Inspect in Technical', onclick: () => onInspect(e.seq) }, icon('chevronRight')),
        more ? more.panel : null);
    }
    case 'approval': {
      if (e.verdict === 'allow') return null;
      const cmd = commandOf(e.args);
      const more = cmd ? disclose(cmd, '') : null;
      if (e.verdict === 'deny') return h('li', { class: `act-gate deny${more ? ' has-cmd' : ''}` }, icon('shield'), h('span', null, h('strong', null, 'Blocked: '), e.reason || 'the rules do not allow this'), more?.toggle, more?.panel);
      if (!e.answer) return null;
      return h('li', { class: `act-gate${e.answer === 'no' ? ' deny' : ''}${more ? ' has-cmd' : ''}` }, icon('shield'), h('span', null, h('strong', null, `${ANSWER[e.answer] || e.answer}: `), e.reason || e.tool || ''), more?.toggle, more?.panel);
    }
    case 'strategy': case 'workflow_progress': case 'procedure': case 'criteria': case 'route':
      return note(noteText(e), e.failure || e.contradiction ? 'alert' : 'info');
    case 'verify':
      return e.ok ? null : note(noteText(e));
    case 'end': {
      const ok = e.status === 'done' && e.verified === 'yes';
      const words = e.status === 'done' ? (ok ? 'finished' : 'may be wrong (not confirmed)') : (STATUS[e.status] || e.status).toLowerCase();
      return h('li', { class: `act-end ${ok ? 'ok' : e.status === 'done' ? 'unsure' : 'bad'}` },
        h('span', { class: 'act-end-word' }, `Turn ${ctx.turn || 1} ended: ${e.completion?.replaceAll('_', ' ') || words}`),
        e.answer || e.error ? h('span', { class: 'act-end-line' }, clip(firstLine(e.answer || e.error), 220)) : null);
    }
    case 'checkpoint':
      return h('li', { class: 'act-checkpoint' }, icon('bookmark'), h('span', { class: 'act-text' }, h('strong', null, e.label || 'Checkpoint')),
        h('span', { class: 'act-time' }, timeOf(e)),
        button('Rewind here', () => rewindTo(sid, e), { kind: 'quiet small rewind', icon: 'undo' }));
    case 'pause':
      return note(e.on ? 'Paused by you' : 'Resumed', e.on ? 'pause' : 'play');
    case 'fork':
      return h('li', { class: 'act-note' }, icon('undo'), h('span', null, 'Rewound to here from an earlier task.'), button('Open the original', () => set({ current: e.source }), { kind: 'link' }));
    case 'project_settings':       // logged at run start: the project file's widening keys, ignored
      return note(noteText({ type: e.type, note: e.note }), 'alert');
    case 'unpriced':               // the cost limit cannot count this model (loop.py)
      return note(noteText(e), 'info');
    case 'mode': case 'retry': case 'compaction': case 'compaction_short':
      return note(noteText(e));
    default:
      return null;                 // reminders, system text, changes: Technical shows them
  }
}

function turnHead(n, text, effort, e) {
  return h('li', { class: 'act-turn' },
    h('div', { class: 'act-turn-top' }, h('span', { class: 'act-turn-n' }, `Turn ${n}`), effort ? h('span', { class: 'act-flag' }, `Effort ${effort}`) : null, h('span', { class: 'act-time' }, timeOf(e))),
    h('p', { class: 'act-turn-text' }, text));
}

function note(text, ic = 'dot') {
  return h('li', { class: 'act-note' }, icon(ic), h('span', null, text));
}

/** One step of the run as a row for the conversation (tools, gates, checkpoints, notes, the agent's
 * words between them). Messages (goal, follow-ups, answers) are drawn by the thread itself. */
export function stepRow(e, sid, onInspect) {
  if (['start', 'user', 'end'].includes(e.type)) return null;
  return entry(e, { turn: 0 }, sid, onInspect);
}
