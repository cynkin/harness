// Run primitives shared by the workspace views (internal notes): the command block,
// approval and question cards, the run's verdict in words, and the run actions.
import { createMenu } from '../ui/menu.js';
import { linesBelow, whyEnded } from '../ui/left.js';
import { byHand, byWindows, armKey, guardField, forgive } from '../ui/gesture.js';
import { h, button, iconButton, duration, count, STATUS, isLive, copyText, clockTime, toMs } from '../dom.js';
import { icon } from '../icons.js';
import { keyLabel, browserKeyName } from '../ui/keys.js';
import { mark } from '../ui/mark.js';
import { state, set, run as runOf, currentSession, touch } from '../store.js';
import { get, post, del, enc } from '../api.js';
import { summarize, askTitle } from '../summary.js';
import { plain, says } from '../ui/title.js';
import { toast, loadRun, refreshSessions } from '../app.js';
import { confirmSheet } from './sheets.js';
import { screenCapsule } from './screen.js';
import { parseSgr, promptFor, storedOutput, stripUnsafe } from '../term.js';

export const fail = (e) => toast(e.message, 'error');
// An answer box a program filled (UI Automation sets a value with no key pressed) is emptied
// (gesture.js guardField): the person's press must never send the agent's words.
const FIELD_CLEARED = 'That box was changed by a program, not your typing, so it was emptied. Type your answer.';
// The first line that says something, without Markdown marks (lists and previews show plain words).
export const firstLine = (t) => String(t || '').split('\n')
  .map(plain).find(says) || '';
/** A task's name in the sidebar, the bar and the large title (app-v4.md, section 4): the goal's
 * first line, as the sessions carry no shorter name. */
export const taskName = (goal) => firstLine(goal) || 'Untitled task';
export const pct = (v) => `${Math.round(v > 1 ? v : v * 100)}%`;

export async function copy(text) {
  if (await copyText(text)) toast('Copied to clipboard.');
  else toast('Clipboard access is unavailable in this window.', 'error');
}

// --- the run's state in words ---

export function lastEnd(r) {
  for (let i = r.events.length - 1; i >= 0; i--) if (r.events[i].type === 'end') return r.events[i];
  return null;
}

/** The plan the agent wrote last, or null. */
export function planOf(id) {
  const r = runOf(id);
  for (let i = r.events.length - 1; i >= 0; i--) {
    const e = r.events[i];
    if (e.type === 'tool' && e.name === 'update_plan' && Array.isArray(e.args?.steps)) return e.args.steps;
  }
  return null;
}

/**
 * The verdict: [kind, title, explanation]. kind is need | work | paused | done | unsure | doubt | stop.
 * "done" only when the check agreed; an unchecked answer never reads as plain done.
 */
export function verdictOf(r, s) {
  const status = r.status || s?.status;
  const q = r.pending[0];
  if (q || status === 'waiting') {
    const line = !q ? 'The agent is waiting for you.' : q.kind === 'question' ? firstLine(q.question) : q.what || summarize(q.tool, q.args, '').text;
    return ['need', 'Waiting for you', line];
  }
  if (status === 'running') return ['work', 'Working', ''];
  if (status === 'paused') {
    // Paused because the person took over the run's browser (app-v4.md 6a): Hand back resumes it.
    if (screenCapsule().taken) return ['paused', 'You have the browser', `Hand back gives it to the run (${browserKeyName()}).`];
    const key = state.info?.config?.desktop?.handover_key;
    return ['paused', 'Paused', key ? `${keyLabel(key)} hands it back.` : 'Resume hands it back.'];
  }
  if (!status) return null;
  const end = lastEnd(r);
  const verified = end?.verified ?? s?.verified;
  if (status === 'done') {
    // Success is the expected case: no word, no colour. An unconfirmed answer is marked, because it may be wrong.
    if (verified === 'yes') return ['done', '', ''];
    if (verified === 'no') return ['unsure', 'May be wrong', 'The check did not agree with the answer. Look at it before you rely on it.'];
    return ['unsure', 'May be wrong', 'No check ran on this answer. Look at it before you rely on it.'];
  }
  if (status === 'doubted') return ['doubt', 'May be wrong', String(verified || '').replace(/^doubted:\s*/, '') || 'The check did not agree with the answer.'];
  // A finished plan waits for the person's Approve: it needs them, it did not fail.
  if (status === 'plan') return ['need', 'Plan ready', 'Nothing has been changed. Approve it, or write what to change.'];
  if (status === 'error') return ['stop', 'Failed', whyEnded(end) ? `It stopped on an error: ${firstLine(whyEnded(end))}` : 'It stopped on an error.'];
  if (status === 'gave_up') return ['stop', 'Gave up', firstLine(end?.answer) || 'The agent could not find a way to finish.'];
  if (status === 'out_of_budget') return ['stop', 'Stopped at a limit', firstLine(end?.answer) || 'It used up its steps, time or tokens before finishing.'];
  // No end was logged (a crash, a restart of the PC): nobody stopped it.
  if (status === 'stopped' && s?.cut_off) return ['stop', 'Cut off', 'It was cut off before it finished. Resume carries on from where it was.'];
  if (status === 'stopped') return ['stop', 'Stopped', 'It was stopped before it finished. Resume carries on from where it was.'];
  return ['stop', STATUS[status] || status, firstLine(end?.error) || firstLine(end?.answer)];
}

/** A task's kind for lists: need | work | paused | done | unsure | doubt | stop. */
export function kindOf(s) {
  return s.status === 'waiting' || s.status === 'plan' ? 'need' : s.status === 'running' ? 'work' : s.status === 'paused' ? 'paused'
    : s.status === 'done' ? (s.verified === 'yes' ? 'done' : 'unsure') : s.status === 'doubted' ? 'doubt' : 'stop';
}
export const KIND_ICON = { need: 'shield', work: 'spark', paused: 'pause', done: 'check', unsure: 'alert', doubt: 'alert', stop: 'x' };
// The words lists use. A task that worked says nothing; one that ended badly is a red mark.
export const KIND_WORD = { need: 'Needs you', work: 'Running', paused: 'Paused', done: '', unsure: 'May be wrong', doubt: 'May be wrong', stop: '' };
const KIND_LABEL = { ...KIND_WORD, done: 'Finished', stop: 'Did not finish' };
/** The mark that says a task's kind by shape and colour (ui/mark.js); none for one that worked. */
const KIND_MARK = { need: 'need', work: 'run', paused: 'pause', unsure: 'ask', doubt: 'ask', stop: 'fail' };
export const kindGlyph = (kind, label = KIND_LABEL[kind]) => (kind === 'done' ? null : h('span', { class: 'kglyph' }, mark(KIND_MARK[kind] || 'fail', label)));

/** One line for a task in lists: what it is doing now, or how it ended. */
export function previewOf(s) {
  const r = state.runs.get(s.id);
  const q = r?.pending?.[0];
  if (s.status === 'plan') return 'Plan ready · approve it or ask for changes';
  if (s.status === 'waiting') return q ? (q.kind === 'question' ? `Question: ${firstLine(q.question)}` : `Permission: ${q.what || summarize(q.tool, q.args, '').text}`) : 'Waiting for your answer';
  if (s.status === 'running' || s.status === 'paused') {
    const plan = r && r.load === 'ready' ? planOf(s.id) : null;
    const i = plan ? plan.findIndex((x) => x.status === 'in_progress') : -1;
    const lead = s.status === 'paused' ? 'Paused' : 'Working';
    return i >= 0 ? `${lead} · ${plan[i].text}` : lead;
  }
  const end = r && r.load === 'ready' ? lastEnd(r) : null;
  if (s.status === 'doubted') return `May be wrong: ${firstLine(String(s.verified || '').replace(/^doubted:\s*/, '')) || 'the check disagreed'}`;
  if (s.status === 'done' && s.verified !== 'yes') return end?.answer ? `May be wrong · ${firstLine(end.answer)}` : 'May be wrong';
  // Worked, or ended badly (the red mark says which): what it said. Counts of steps and seconds
  // are in the task itself, not repeated per row.
  if (kindOf(s) === 'stop') {
    // Ended badly: why, when it is known; otherwise what kind of end it was.
    const why = end?.error || end?.answer || s.error || s.reason || '';
    return why ? firstLine(why) : (s.cut_off ? 'It was cut off before it finished.' : s.status === 'stopped' ? 'You stopped it before it finished.' : s.status === 'out_of_budget' ? 'It used up its budget before finishing.' : s.status === 'gave_up' ? 'It could not find a way to finish.' : 'It hit an error before finishing.');
  }
  return end?.answer ? firstLine(end.answer) : end?.error ? firstLine(end.error) : '';
}

// Totals over the end events: cost and steps summed, cache hit = cached / prompt over all of them.
export function totals(r) {
  if (r._tot && r._tot.n === r.events.length) return r._tot;
  const t = { n: r.events.length, turns: 0, steps: 0, cost: 0, cache: null, tokens: 0, reasoning: 0 };
  let prompt = 0, cached = 0;
  for (const e of r.events) {
    if (e.type !== 'end') continue;
    t.turns++; t.steps += e.steps || 0; t.cost += e.usage?.cost || 0;
    t.tokens += (e.usage?.prompt || 0) + (e.usage?.completion || 0); t.reasoning += e.usage?.reasoning || 0;
    prompt += e.usage?.prompt || 0; cached += e.usage?.cached || 0;
  }
  if (prompt) t.cache = cached / prompt;
  return (r._tot = t);
}

// --- run actions ---

export async function act(id, what) {
  try { await post(`/api/sessions/${enc(id)}/${what}`); refreshSessions(); }
  catch (e) { fail(e); }
}

export async function stopCurrent() {
  const s = currentSession();
  if (!s || !isLive(runOf(s.id).status || s.status)) return;
  try { await post(`/api/sessions/${enc(s.id)}/stop`); toast('Stopping the run.'); refreshSessions(); }
  catch (e) { fail(e); }
}

// A run that is not going writes its checkpoint with no listener: fetch the new event.
export async function addCheckpoint(id) {
  const r = runOf(id);
  const n = r.events.filter((e) => e.type === 'checkpoint').length + 1;
  try {
    await post(`/api/sessions/${enc(id)}/checkpoint`, { label: `Checkpoint ${n}` });
    toast(`Checkpoint ${n} marked.`);
    if (!isLive(r.status || state.sessions.find((x) => x.id === id)?.status)) { r.load = 'idle'; loadRun(id); }
  } catch (e) { fail(e); }
}

export function rewindTo(id, e) {
  const label = e.label || 'this checkpoint';
  confirmSheet({
    title: 'Rewind to this checkpoint?',
    lines: [
      `Files this run changed after “${label}” are put back from their backups, and a new run starts from this point. This run is kept as it is.`,
      'Clicks, sent messages and commands that already ran are not undone. Files the run created after the checkpoint stay where they are.',
    ],
    confirm: 'Rewind',
    onConfirm: async () => {
      const res = await post(`/api/sessions/${enc(id)}/rewind`, { seq: e.seq });
      await refreshSessions();
      set({ current: res.id, view: 'run' });
      const n = res.restored?.length || 0;
      toast(`Rewound. ${n ? `${n} file${n === 1 ? '' : 's'} put back. ` : ''}Write the next request to carry on.`);
    },
  });
}

/** Removes a finished run for good: the caller arms it with a first click. */
export async function removeRun(id) {
  try {
    await del(`/api/sessions/${enc(id)}`);
    state.runs.delete(id);
    set({ current: state.current === id ? null : state.current, sessions: state.sessions.filter((x) => x.id !== id) });
    toast('Task removed.');
  } catch (e) { fail(e); }
}

/** A button that asks twice: the first click arms it for four seconds. */
export function armedButton(text, armedText, onConfirm, opts = {}) {
  let armed = false;
  const b = button(text, (ev) => {
    ev.stopPropagation();
    if (!armed) {
      armed = true; b.lastChild.textContent = armedText; b.classList.add('danger');
      setTimeout(() => { armed = false; b.lastChild.textContent = text; b.classList.remove('danger'); }, 4000);
      return;
    }
    onConfirm();
  }, opts);
  return b;
}

export async function exportRun(id, fmt = 'md') {
  if (!id) { toast('Open a task first.', 'error'); return; }
  try {
    const f = await get(`/api/sessions/${enc(id)}/export?format=${fmt}`);
    const url = URL.createObjectURL(new Blob([f.content], { type: f.kind }));
    const a = h('a', { href: url, download: f.filename, hidden: true });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    toast(`Saved ${f.filename} to your downloads.`);
  } catch (e) { fail(e); }
}

/** A small menu under a button; items are [label, fn, cls?, {kbd, hint}?], '-' or null (ui/menu.js). */
export function menuButton(label, items, opts = {}) {
  return createMenu(label, items, opts);
}

// --- the terminal block: one command, as it runs and after ---

const TAIL = 12;                   // lines shown until "Show all"
const blocks = new Set();          // the blocks that follow a live command

// What a stored shell_run result says, in the shape a live command has.
function storedShell(e) {
  const { text, code } = storedOutput(e?.content);
  const exit = typeof e?.data?.exit === 'number' ? e.data.exit : code;
  const stopped = /^\s*(<data[^>]*>\s*)?stopped by the person/i.test(typeof e?.content === 'string' ? e.content : '');
  return {
    command: e?.args?.command || '', lines: stripUnsafe(text).replace(/\n+$/, '').split('\n'), started: 0, done: true,
    code: exit ?? null, seconds: e?.data?.seconds ?? e?.seconds ?? null, stopped,
    timedOut: exit == null && !stopped && /timed out/i.test(String(e?.content || '').slice(0, 300)), failed: e?.ok === false,
  };
}

/**
 * A terminal block for one command. `shell` is the live record in the store (it keeps
 * filling and the block follows it); without it the block is drawn from the stored result `e`.
 * Text goes in through text nodes only; colour classes come from term.js's fixed set.
 */
export function termBlock({ sid, call, shell = null, e = null, flat = false }) {
  const fixed = shell ? null : storedShell(e);
  const cur = () => shell || fixed;
  // Every line shows, in a box that scrolls and follows the end while you are at the bottom.
  let expanded = true, follow = true, finalDrawn = false, queued = false;
  const prompt = h('div', { class: 'term-prompt mono' });
  const pre = h('pre', { class: 'term-out mono', tabindex: '0', 'aria-label': 'Command output' });
  pre.addEventListener('scroll', () => { follow = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 8; });
  const time = h('span', { class: 'secs term-time' });
  const badge = h('span', { class: 'term-badge', hidden: true });
  const err = h('span', { class: 'error-text small', hidden: true });
  const toggle = button('', () => { expanded = !expanded; draw(); }, { kind: 'quiet small' });
  const stop = button('Stop command', async () => {
    stop.disabled = true; err.hidden = true;
    try { await post(`/api/sessions/${enc(sid)}/calls/${enc(call)}/stop`); }
    catch (x) {
      err.textContent = x.status === 409 ? 'That command is no longer running.' : x.message;
      err.hidden = false;
      if (x.status !== 409) stop.disabled = false;
    }
  }, { kind: 'quiet small', icon: 'stop' });
  const root = h('div', { class: `term${flat ? ' flat' : ''}`, role: 'group', 'aria-label': 'Command output' },
    h('div', { class: 'term-head' }, prompt, time, badge),
    pre,
    h('div', { class: 'term-foot' }, toggle, stop, err));

  function stateOf(s) {
    if (!s.done) return 'running';
    if (s.stopped) return 'stopped';
    if (typeof s.code === 'number') return s.code === 0 ? 'ok' : 'bad';
    return s.timedOut || shell ? 'timeout' : s.failed ? 'failed' : 'none';
  }
  function tickTime() {
    const s = cur();
    const secs = s.done || !s.started ? s.seconds : (Date.now() - s.started) / 1000;
    time.textContent = secs == null ? '' : duration(secs);
  }
  function draw() {
    const s = cur();
    prompt.textContent = promptFor(navigator.platform) + (s.command || '');
    let lines = s.lines.slice();
    if (lines.length && lines[lines.length - 1] === '') lines.pop();
    const hidden = !expanded && lines.length > TAIL;
    if (hidden) lines = lines.slice(-TAIL);
    pre.replaceChildren();
    for (const seg of parseSgr(lines.join('\n'))) {
      if (seg.cls) { const sp = document.createElement('span'); sp.className = seg.cls; sp.textContent = seg.text; pre.append(sp); }
      else pre.append(document.createTextNode(seg.text));
    }
    pre.hidden = !lines.length;
    pre.classList.toggle('open', expanded && !flat);
    toggle.hidden = flat || s.lines.length <= TAIL + 1;
    toggle.lastChild.textContent = expanded ? 'Show less' : `Show all (${s.lines.length - (s.lines[s.lines.length - 1] === '' ? 1 : 0)} lines)`;
    const st = stateOf(s);
    root.dataset.state = st;
    badge.hidden = st === 'running' || st === 'none';
    badge.className = `term-badge ${st}`;
    badge.textContent = { ok: 'exit 0', bad: `exit ${s.code}`, stopped: 'stopped', timeout: 'timed out', failed: 'failed' }[st] || '';
    stop.hidden = st !== 'running' || !shell;
    tickTime();
    if (follow) pre.scrollTop = pre.scrollHeight;
    finalDrawn = st !== 'running';
  }
  const handle = {
    root, draw, tickTime, done: () => cur().done,
    update() {                       // coalesced: at most one redraw a frame
      if (queued || finalDrawn && cur().done) return;
      queued = true;
      requestAnimationFrame(() => { queued = false; draw(); });
    },
  };
  draw();
  if (shell) blocks.add(handle);
  return handle;
}

export function updateBlocks() {
  for (const b of blocks) {
    if (b.root.isConnected) b.seen = true;
    else if (b.seen) { blocks.delete(b); continue; }
    b.update();
  }
}

export function tickBlocks() {
  for (const b of blocks) {
    if (!b.root.isConnected) { if (b.seen) blocks.delete(b); continue; }
    if (!b.done()) b.tickTime();
  }
}

/** A titled, copyable block of text; long text is cut until asked. */
export function block(title, text) {
  const CAP = 20000;
  const pre = h('pre', { class: 'mono code' }, text.length > CAP ? text.slice(0, CAP) : text);
  const wrap = h('div', { class: 'block' },
    h('div', { class: 'block-head' }, h('span', { class: 'block-title' }, title), iconButton('copy', `Copy ${title.toLowerCase()}`, () => copy(text))),
    pre);
  if (text.length > CAP) wrap.append(button(`Show all ${count(text.length)} characters`, (ev) => { pre.textContent = text; ev.currentTarget.remove(); }, { kind: 'quiet small' }));
  return wrap;
}

// --- waiting cards: the person's turn ---

export function answer(rid, body) {
  return post(`/api/requests/${enc(rid)}`, body).then(() => {
    for (const r of state.runs.values()) r.pending = r.pending.filter((p) => p.id !== rid);
    touch('pending');
  }, fail);
}

/** The person's own press on this button; one from the keyboard is confirmed by Windows (gesture.js). */
const pressed = (ev) => byHand(ev.currentTarget) || byWindows(ev);

/** A refused answer: back to the button (a disabled one loses the focus), unless the person went elsewhere. */
const refocus = (el) => { if (!document.activeElement || document.activeElement === document.body) el.focus(); };
const stillOpen = (rid) => !!state.runs.get(state.current)?.pending.some((p) => p.id === rid);

const CHOICES = [['once', 'Allow once'], ['session', 'Allow for this run'], ['always', 'Always allow'], ['no', "Don't allow"]];

// When each request first appeared; a re-render keeps the time, so the key guard in app.js
// measures from the first sight, not the last redraw.
const SEEN = new Map();
function firstSeen(id) {
  if (!SEEN.has(id)) { SEEN.set(id, performance.now()); if (SEEN.size > 200) SEEN.delete(SEEN.keys().next().value); }
  return SEEN.get(id);
}

export function approvalCard(q) {
  const s = summarize(q.tool, q.args, '');
  const secs = state.info?.config?.limits?.approval_seconds;
  const details = h('pre', { class: 'mono code', hidden: true }, JSON.stringify(q.args ?? {}, null, 2));
  const toggle = h('button', { class: 'link', type: 'button', 'aria-expanded': 'false', onclick: () => { details.hidden = !details.hidden; toggle.setAttribute('aria-expanded', String(!details.hidden)); } }, 'Show the exact action');
  // One answer per card: the buttons lock on the first click (a double click cannot send two),
  // and unlock if the answer fails to reach the server.
  const pick = (a, ev) => {
    if (!pressed(ev)) return;        // only the person's own press answers (app-v4.md, Safety)
    const btns = [...actions.querySelectorAll('button')];
    if (btns.some((b) => b.disabled)) return;
    btns.forEach((b) => { b.disabled = true; });
    const btn = ev.currentTarget;
    answer(q.id, { answer: a }).then(() => { if (stillOpen(q.id)) { btns.forEach((b) => { b.disabled = false; }); refocus(btn); } });
  };
  // "Always" only where the gate would save it (q.always is false for an organization's or a
  // project's rule, and kinds no rule may allow). Each answer keeps its own key.
  const actions = h('div', { class: 'card-actions' }, CHOICES.map(([a, label], i) => a === 'always' && q.always === false ? null :
    h('button', { class: `btn ${i === 0 ? 'primary' : a === 'no' ? 'deny' : 'quiet'}`, type: 'button', onclick: (ev) => pick(a, ev), 'aria-keyshortcuts': String(i + 1) },
      h('span', null, label), h('kbd', null, String(i + 1)))));
  // Compact, in the run's flow: a plain title, the reason as one line, the exact subject in a
  // code block that scrolls, with the lines still out of sight counted beside the answers (the end
  // of a long command can be the part that matters), then the answers in one row. The amber
  // frame, the equal-size buttons and the key guard stay: compact is not quieter.
  const subject = String(q.args?.command ?? q.args?.cmd ?? q.args?.path ?? q.args?.url ?? q.what ?? s.text ?? '');
  const code = h('pre', { class: 'mono code ask-subject', tabindex: '0', 'aria-label': 'What it wants to do' }, subject);
  const below = h('p', { class: 'ask-below', role: 'status', hidden: true });
  const countBelow = () => { const t = code.clientHeight ? linesBelow(code, parseFloat(getComputedStyle(code).lineHeight) || 20) : ''; if (below.textContent !== t) below.textContent = t; below.hidden = !t; };
  code.addEventListener('scroll', countBelow, { passive: true });
  const more = h('button', { class: 'link small', type: 'button', hidden: true, onclick: () => { const open = code.classList.toggle('open'); more.textContent = open ? 'Show less' : 'Show all'; countBelow(); } }, 'Show all');
  if (globalThis.ResizeObserver) new ResizeObserver(() => { if (code.scrollHeight > code.clientHeight + 2) more.hidden = false; countBelow(); }).observe(code);
  return h('section', { class: 'card ask compact', role: 'group', 'aria-label': 'Permission needed', tabindex: '-1', dataset: { rid: q.id, key: q.id, shown: String(firstSeen(q.id)) } },
    h('div', { class: 'card-head' }, mark('need'), h('h2', null, askTitle(q.tool, s))),
    q.why ? h('p', { class: 'why' }, q.why) : null,
    q.rule ? h('p', { class: 'why rule small muted' }, icon('shield'), q.rule) : null,
    code,
    h('div', { class: 'ask-links' }, more, h('span', { class: 'spacer' }), toggle),
    details,
    below,
    actions,
    secs ? h('p', { class: 'card-timeout' }, `No answer in ${duration(secs)} counts as don't allow.`) : null);
}

export function questionCard(q) {
  if (Array.isArray(q.options) && q.options.length) return choiceCard(q);
  const ta = guardField(h('textarea', { class: 'input', rows: 3, 'aria-label': 'Your answer', placeholder: 'Type your answer' }), () => toast(FIELD_CLEARED, 'error'));
  // Every answer needs the person's own press on what sends it (gesture.js, app-v4.md Safety).
  const send = (by, ev) => { if (!(byHand(by) || byWindows(ev)) || !ta.typedByHand()) return; const text = ta.value.trim(); if (text) answer(q.id, { text }); else ta.focus(); };
  ta.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); armKey(ev, ta); send(ta); } });
  const card = h('section', { class: 'card ask question', role: 'group', 'aria-label': 'Question from the agent', tabindex: '-1', dataset: { rid: q.id, key: q.id } },
    h('div', { class: 'card-head' }, mark('ask'), h('h2', null, q.question || 'The agent asks'), h('small', null, 'The agent asks')),
    ta,
    h('div', { class: 'card-actions' }, h('span', { class: 'small muted' }, 'Ctrl+Enter to send'), h('span', { class: 'spacer' }),
      button("Don't answer", (ev) => { if (pressed(ev)) answer(q.id, { text: '', answer: 'no' }); }, { kind: 'quiet' }),
      button('Send answer', (ev) => send(ev.currentTarget, ev), { kind: 'primary' })));
  return card;
}

// A question with choices: one button per option (checkboxes and Send when several may be
// picked) and an "Other…" box. The answer is the option's own words, several joined by ", ".
// Nothing is pre-selected, and the card answers once.
function choiceCard(q) {
  let sent = false;
  // A box ticked by a program (UI Automation Toggle) is unticked: the person's Send must send
  // only the person's choices.
  const undoUnpressed = (ev) => {
    if (byHand(ev.target)) { forgive(ev.target); return; }     // a tick by its key is the person's too
    ev.target.checked = !ev.target.checked;
    forgive(ev.target);
    toast('That choice was changed by a program, not your press, so it was undone.', 'error');
  };
  // Every answer needs the person's own press on what sends it (gesture.js, app-v4.md Safety).
  const lock = (on) => { sent = on; card.querySelectorAll('button, input').forEach((b) => { b.disabled = on; }); };
  const send = (text, by, ev) => {
    if (sent || !text || !(byHand(by) || byWindows(ev))) return;
    lock(true);
    // Refused (a declined Windows prompt): the question is still open and can be answered again.
    answer(q.id, { text }).then(() => { if (stillOpen(q.id)) { lock(false); refocus(by); } });
  };
  const other = guardField(h('input', { class: 'input', type: 'text', placeholder: 'Other…', 'aria-label': 'Another answer' }), () => toast(FIELD_CLEARED, 'error'));
  other.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && other.value.trim()) { ev.preventDefault(); armKey(ev, other); if (other.typedByHand()) send(other.value.trim(), other); } });
  // Keys 1 to 9 pick the first nine (ui/answerkeys.js), shown as on an approval.
  const keyOf = (i) => (i < 9 ? String(i + 1) : null);
  const words = (o, i) => [h('span', null, o), keyOf(i) && h('kbd', null, keyOf(i))];
  const picks = q.multi
    ? h('div', { class: 'choice-list', role: 'group', 'aria-label': 'Choices' }, q.options.map((o, i) => h('label', { class: 'check choice' }, h('input', { type: 'checkbox', value: o, onchange: undoUnpressed, 'aria-keyshortcuts': keyOf(i) }), words(o, i))))
    : h('div', { class: 'choice-list', role: 'group', 'aria-label': 'Choices' }, q.options.map((o, i) => h('button', { class: 'btn choice', type: 'button', onclick: (ev) => send(o, ev.currentTarget, ev), 'aria-keyshortcuts': keyOf(i) }, words(o, i))));
  const submit = (ev) => {
    const chosen = [...picks.querySelectorAll('input:checked')].map((x) => x.value);
    if (other.typedByHand() && other.value.trim()) chosen.push(other.value.trim());
    send(chosen.join(', '), ev.currentTarget, ev);
  };
  const card = h('section', { class: 'card ask question', role: 'group', 'aria-label': 'Question from the agent', tabindex: '-1', dataset: { rid: q.id, key: q.id, shown: String(firstSeen(q.id)) } },
    h('div', { class: 'card-head' }, mark('ask'), h('h2', null, q.question || 'The agent asks'), h('small', null, 'The agent asks')),
    picks,
    h('div', { class: 'choice-other' }, other, q.multi ? null : button('Send', (ev) => { if (other.typedByHand()) send(other.value.trim(), ev.currentTarget, ev); }, { kind: 'quiet' })),
    h('div', { class: 'card-actions' }, h('span', { class: 'spacer' }),
      button("Don't answer", (ev) => { if (!sent && pressed(ev)) { lock(true); answer(q.id, { text: '', answer: 'no' }).then(() => { if (stillOpen(q.id)) lock(false); }); } }, { kind: 'quiet' }),
      q.multi ? button('Send answer', submit, { kind: 'primary' }) : null));
  return card;
}

// --- context figures ---

const CTX_EVERY = 2000, CTX_LOST = 15000;     // ms between two loads during a run; when an unanswered one is given up
// Loaded when the view opens, during a run after a reply (followContext), and after an end or a compaction.
export async function refreshContext(id) {
  const r = runOf(id);
  if (r.ctxLoading) { r.ctxAgain = true; return; }
  r.ctxLoading = true; r.ctxAt = Date.now();
  let timer = 0;
  const lost = new Promise((_, no) => { timer = setTimeout(() => no(new Error('The server did not answer.')), CTX_LOST); });
  try { r.ctxData = await Promise.race([get(`/api/sessions/${enc(id)}/context`), lost]); r.ctxError = ''; }
  catch (e) { r.ctxError = e.message; }
  clearTimeout(timer);
  r.ctxLoading = false;
  if (r.ctxAgain) { r.ctxAgain = false; return refreshContext(id); }
  touch('ctx');
}

/** After a model reply: the figures follow the run, loaded once in CTX_EVERY at most; the last reply always counts. */
export function followContext(id) {
  const r = runOf(id);
  r.ctxTimer ||= setTimeout(() => { r.ctxTimer = 0; refreshContext(id); }, Math.max(0, (r.ctxAt || 0) + CTX_EVERY - Date.now()));
}

// The latest assistant event's prompt tokens over the model's limit; after a compaction the server's own figure.
export function meterInfo(id) {
  const c = id && runOf(id).ctxData;
  if (!c || !c.limit) return null;
  const events = runOf(id).events;
  let used = null;
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.type === 'compaction') break;
    if (e.type === 'assistant' && e.usage?.prompt != null) { used = e.usage.prompt; break; }
  }
  if (used == null) used = c.used ?? c.prompt_last_call ?? 0;
  return { used, limit: c.limit, pct: (used / c.limit) * 100 };
}

export const kTokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1).replace(/\.0$/, '')}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));

export const timeOf = (e) => (e?.t ? clockTime(toMs(e.t)) : '');

// --- shared bits ---

/** Lines still to come, at the height and place of real ones. */
export function skeleton(n = 8) {
  return h('div', { class: 'skeleton', 'aria-busy': 'true', 'aria-label': 'Loading' },
    Array.from({ length: n }, (_, i) => h('div', { class: 'sk-row', style: `width:${40 + ((i * 37) % 50)}%` })));
}

export function errorBox(text, retry) {
  return h('div', { class: 'error-box', role: 'alert' }, icon('alert'), h('span', null, text), retry ? button('Try again', retry, { kind: 'quiet' }) : null);
}
