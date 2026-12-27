// Scheduled (docs/designs/scheduled-app.md): a place of its own beside the sidebar. The list on the
// left; on the right the open schedule (Run now, Edit, Turn off, Delete, its past runs), the form
// for a new or changed one, or the empty page. A History tab shows every scheduled and automation
// run, skip and not-run together (docs/designs/scheduled-history.md). Schedules live in <home>/schedules.toml and each has
// its own system task (cuse/schedule.py); this page makes and changes them through /api/schedules.
import { h, clear, button, STATUS, toMs } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, base, MODES } from '../store.js';
import { get, post, put, del, enc } from '../api.js';
import { toast, startTask, openTask } from '../app.js';
import { confirmSheet } from './sheets.js';
import { skeleton, errorBox } from './run.js';
import { createSelect } from '../ui/select.js';
import { wsKey, loadWorkspaces } from './nav.js';
import { pickedWhen, nextRuns, dayKey } from '../ui/when.js';
import { calendar } from '../ui/calendar.js';

const BAD = ['failed', 'gave_up', 'out_of_budget', 'error'];   // red; a stopped run is not a failure
const SMODES = MODES.filter(([k]) => k !== 'goal');          // never goal mode: nobody is there to read its yes
// The empty page's examples: the words on the button, and what they fill in. The day is still the person's to pick.
const IDEAS = [
  ['Every morning, summarise the new files in Downloads into a note.',
    { every: 'day', time: '08:00', goal: 'Summarise the new files in Downloads into a note.' }],
  ['Weekdays at 18:00, check the prices on my watch list and log them.',
    { every: 'weekday', time: '18:00', goal: 'Check the prices on my watch list and log them.' }],
  ['Every week, tidy the desktop into folders by file type.',
    { every: 'week', goal: 'Tidy the desktop into folders by file type.' }]];
const REPEATS = [['once', 'Never'], ['day', 'Every day'], ['weekday', 'Weekdays'], ['week', 'Every week'], ['hour', 'Every hour']];

let el = {};
let pick = null;            // the open schedule's id, 'new', or null (the first one)
let editing = null;         // the id being edited, or null
let draft = null;           // fields to fill the form with (from New task's Schedule)
let paused = false;
let rows = null;            // the schedules as last loaded; null while loading
let failed = '';
let tab = 'schedules';      // schedules | history
let hist = null;            // {entries, sources} from /api/schedule-history; null while loading
let histFailed = '';
let histAt = 0;             // when it was last asked for, so a busy sessions list does not flood it
const filt = { out: 'all', src: null };   // History's filters: outcome, and one schedule id or null

/** Open Scheduled: on a schedule (id), on the form ('new', with `fill` from New task), or the list. */
export function openScheduled(where = null, fill = null) {
  if (where === 'history') { tab = 'history'; where = null; } else tab = 'schedules';
  pick = typeof where === 'string' ? where : null;
  editing = null;
  draft = fill;
  if (base() === 'scheduled') render(); else set({ view: 'scheduled' });
  load();
}

export function mountScheduled(main) {
  el.root = h('section', { class: 'sched', hidden: true, 'aria-label': 'Scheduled' });
  main.append(el.root);
  on(['view'], () => {
    const active = base() === 'scheduled';
    el.root.hidden = !active;
    if (active && !el.root.childElementCount) render();
  });
  loadWorkspaces();
  on(['sessions'], () => {
    if (base() !== 'scheduled') return;
    if (Date.now() - histAt > 5000) loadHistory();
    if (pick !== 'new' && !editing) drawRight();
  });
  load();
}

async function load() {
  try {
    const [list, p] = await Promise.all([get('/api/schedules'), get('/api/schedule-pause').catch(() => ({ paused: false }))]);
    rows = list; paused = !!p.paused; failed = '';
    set({ schedules: list });
  } catch (e) { failed = e.message; rows = rows || null; }
  if (base() === 'scheduled') render();
  loadHistory();
}

async function loadHistory() {
  histAt = Date.now();
  try { hist = await get('/api/schedule-history'); histFailed = ''; } catch (e) { histFailed = e.message; }
  if (base() !== 'scheduled') return;
  if (tab === 'history') render(); else if (pick !== 'new' && !editing) drawRight();
}

// --- words ---

const cap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : '');
const repeats = (s) => (s.every === 'once' ? `Once, ${at(s.run_at)}` : cap(s.when));   // a one-time run's date in the page's words
const modeName = (m) => (MODES.find(([k]) => k === m) || [])[1] || m;
const wsName = (folder) => {
  const w = (state.workspaces || []).find((x) => wsKey(x.folder) === wsKey(folder));
  return w ? w.name : String(folder || '').split(/[\\/]/).filter(Boolean).pop() || '';
};
const two = (n) => String(n).padStart(2, '0');
const hm = (d) => `${two(d.getHours())}:${two(d.getMinutes())}`;
/** "Today 08:00", "Tomorrow 08:00", "Mon 9 Dec 08:00". */
function at(iso) {
  if (!iso) return '';
  const d = new Date(iso), now = new Date();
  const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 864e5);
  if (days === 0) return `Today ${hm(d)}`;
  if (days === 1) return `Tomorrow ${hm(d)}`;
  if (days === -1) return `Yesterday ${hm(d)}`;
  return `${d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })} ${hm(d)}`;
}
// --- the place ---

/** The last run, as a dot and a few words: ok, needs (it refused something) or bad. */
function lastOf(s) {
  if (!s.last) return null;
  if (s.last.refused) return ['needs', 'Last run refused something'];
  if (BAD.includes(s.last.status)) return ['bad', `Last run ${String(STATUS[s.last.status] || s.last.status).toLowerCase()}`];
  return ['ok', 'Last run done'];
}

function render() {
  if (!el.root) return;
  const tabBtn = (k, t) => h('button', { class: `sd-tab${tab === k ? ' on' : ''}`, type: 'button', role: 'tab', 'aria-selected': String(tab === k),
    onclick: () => { tab = k; if (k === 'schedules') filt.src = null; render(); } }, t);
  const tabs = h('div', { class: 'sd-tabs', role: 'tablist', 'aria-label': 'Show' }, tabBtn('schedules', 'Schedules'), tabBtn('history', 'History'));
  const head = h('div', { class: 'sd-head' }, h('h1', null, 'Scheduled'), h('span', { class: 'sd-sp' }),
    tab === 'schedules' && rows && rows.length ? button('New', () => { pick = 'new'; editing = null; draft = null; render(); }, { kind: 'quiet sd-new', icon: 'plus', title: 'A new schedule' }) : null);
  el.list = h('div', { class: 'sd-list', role: 'list' });
  el.right = h('div', { class: 'sd-right' });
  if (tab === 'history') {
    clear(el.root, h('div', { class: 'sd-left' }, head, tabs, el.list, null), h('div', { class: 'sd-scroll' }, el.right));
    drawFilters();
    drawHistory();
    return;
  }
  const pauseSw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: !paused, 'aria-label': 'Scheduled runs are on',
    onchange: async () => {
      try { paused = !!(await put('/api/schedule-pause', { paused: !pauseSw.checked })).paused; } catch (e) { toast(e.message, 'error'); }
      load();
    } });
  const foot = rows && rows.length ? h('label', { class: 'sd-pause' }, pauseSw,
    h('span', null, paused ? 'Paused: nothing starts until you turn this on' : 'Scheduled runs are on')) : null;
  clear(el.root, h('div', { class: 'sd-left' }, head, tabs, el.list, foot), h('div', { class: 'sd-scroll' }, el.right));
  drawList();
  drawRight();
}

/** "Today", "Tomorrow", "This week", "Later", "Off": the list's groups. */
function whenGroup(s) {
  if (s.enabled === false || !s.next) return 'Off';
  const days = Math.round((new Date(s.next).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 864e5);
  return days <= 0 ? 'Today' : days === 1 ? 'Tomorrow' : days < 7 ? 'This week' : 'Later';
}

function drawList() {
  if (failed && !rows) return clear(el.list, errorBox(`Schedules could not be loaded. ${failed}`, load));
  if (!rows) return clear(el.list, skeleton(3));
  if (!rows.length) return clear(el.list);
  const open = current();
  const row = (s) => {
    const off = s.enabled === false;
    const last = lastOf(s);
    const nextAt = s.next ? new Date(s.next) : null;
    const on_ = open && open.id === s.id && pick !== 'new';
    return h('button', { class: `sd-item${on_ ? ' on' : ''}${off ? ' off' : ''}`, type: 'button', role: 'listitem',
      'aria-current': on_ ? 'true' : null, onclick: () => { pick = s.id; editing = null; render(); } },
      h('span', { class: 'sd-clock' }, off || !nextAt ? '—' : hm(nextAt)),
      h('span', { class: 'sd-item-t' }, s.goal),
      h('span', { class: 'sd-item-m' },
        off ? 'Off' : repeats(s),
        last && last[0] !== 'ok' ? h('span', { class: `sd-flag ${last[0]}` }, ` · ${last[1].toLowerCase()}`) : ''));
  };
  const order = ['Today', 'Tomorrow', 'This week', 'Later', 'Off'];
  const sorted = [...rows].sort((a, b) => (order.indexOf(whenGroup(a)) - order.indexOf(whenGroup(b))) || String(a.next || '').localeCompare(String(b.next || '')));
  const out = [];
  let g = null;
  for (const s of sorted) {
    if (whenGroup(s) !== g) { g = whenGroup(s); out.push(h('h3', { class: 'sd-group' }, g)); }
    out.push(row(s));
  }
  clear(el.list, out);
}

const current = () => (rows || []).find((s) => s.id === pick) || (pick === 'new' ? null : (rows || [])[0]) || null;

function drawRight() {
  if (!el.right) return;
  if (!rows) return clear(el.right, failed ? null : skeleton(4));
  if (pick === 'new' || editing) return clear(el.right, form(editing ? rows.find((s) => s.id === editing) : null));
  if (!rows.length) return clear(el.right, empty());
  const s = current();
  if (!s) return clear(el.right, empty());
  const off = s.enabled === false;
  const coming = off || paused ? [] : nextRuns(s, 3);
  const block = (title, ...kids) => h('section', { class: 'sd-block', 'aria-label': title }, h('h3', null, title), ...kids);
  const fact = (k, val) => h('div', { class: 'sd-fact' }, h('dt', null, k), h('dd', null, val));
  clear(el.right,
    h('header', { class: 'sd-top' },
      h('h2', { class: 'sd-big' }, s.goal),
      h('p', { class: 'sd-say' }, off ? 'Off. It will not start until you turn it on.' : paused ? 'Paused with every schedule.' : `${repeats(s)}.`)),
    h('div', { class: 'sd-acts' },
      button('Run now', () => runNow(s), { kind: 'primary', icon: 'play', title: 'Start it now as a task, with you here to answer' }),
      button('Edit', () => { editing = s.id; render(); }, { kind: 'quiet', icon: 'pencil' }),
      button(off ? 'Turn on' : 'Turn off', () => setOn(s, off), { kind: 'quiet' }),
      h('span', { class: 'sd-sp' }),
      button('Delete', () => confirmSheet({
        title: 'Delete this schedule?', danger: true, confirm: 'Delete',
        lines: [s.goal, 'Its Windows task is removed too. Past runs stay in your tasks.'],
        onConfirm: async () => { await del(`/api/schedules/${enc(s.id)}`); pick = null; toast('Schedule deleted.'); await load(); },
      }), { kind: 'quiet sd-del' })),
    s.installed === false ? h('p', { class: 'sd-warn' }, 'Its Windows task is missing, so it will not start. Open Edit and save it again to make the task anew.') : null,
    block('Next',
      coming.length ? h('ol', { class: 'sd-next' }, coming.map((t) => h('li', null, at(t.toISOString()))))
        : h('p', { class: 'muted' }, off ? 'Nothing: it is off.' : paused ? 'Nothing while scheduled runs are paused.' : 'No more runs.')),
    block('Details', h('dl', { class: 'sd-facts' },
      fact('Mode', modeName(s.mode)),
      fact('Workspace', wsName(s.workdir)),
      s.active_from ? fact('Only between', `${s.active_from}–${s.active_to}`) : null,
      s.skip_on_battery ? fact('On battery', 'Skipped') : null)),
    runsOf(s, off));
}

/** The open schedule's past runs: its history entries (skips and refusals named), or its sessions
 * while the history has not loaded. */
function runsOf(s, off) {
  const none = h('p', { class: 'muted' }, off ? 'No runs yet. It is off.' : `No runs yet. The first is ${at(s.next) || 'not set'}.`);
  let body;
  if (hist) {
    const mine = hist.entries.filter((e) => e.id === s.id);
    body = mine.length ? [...mine.slice(0, 12).map((e) => entryRow(e, false)),
      h('button', { class: 'sd-more', type: 'button', onclick: () => { tab = 'history'; filt.src = s.id; filt.out = 'all'; render(); } },
        mine.length > 12 ? `All ${mine.length} in History` : 'Open in History', icon('chevronRight'))] : none;
  } else {
    const runs = (state.sessions || []).filter((x) => x.scheduled === s.id).sort((a, b) => b.started - a.started);
    body = runs.length ? runs.map((r) => {
      const bad = BAD.includes(r.status);
      return h('button', { class: 'sd-run', type: 'button', onclick: () => openTask(r.id, { focus: true }) },
        h('span', { class: `sd-dot ${bad ? 'bad' : 'ok'}` }), h('span', null, at(toMs(r.started))),
        h('span', { class: bad ? 'bad' : '' }, STATUS[r.status] || r.status), icon('chevronRight'));
    }) : none;
  }
  return h('section', { class: 'sd-runs', 'aria-label': 'Past runs' }, h('h3', null, 'Runs'), body);
}

// --- history ---

const ORDER = { bad: 4, needs: 3, live: 2, ok: 1, skipped: 0 };     // a day's square takes its worst
/** ok | needs | bad | skip | live: the colour and filter an entry falls under. */
function outcome(e) {
  if (e.kind === 'skipped') return 'skipped';
  if (e.kind === 'not_run') return 'bad';
  if (e.status === 'running') return 'live';
  if (e.refused && e.refused.length) return 'needs';
  return BAD.includes(e.status) ? 'bad' : 'ok';
}
const OUTS = [['all', 'All'], ['needs', 'Needs you'], ['bad', 'Failed or not run'], ['skipped', 'Skipped']];
const passes = (e, out = filt.out, src = filt.src) => (out === 'all' || outcome(e) === out) && (!src || e.id === src);
function dayName(d) {
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  return d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short', year: days > 300 ? 'numeric' : undefined });
}
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const srcName = (id) => {
  const s = hist && hist.sources[id];
  return s && s.goal ? s.goal : id.startsWith('auto-') ? 'A removed automation' : 'A removed schedule';
};

/** What happened, in words: one line (and the refusals, each named). */
function said(e) {
  const o = outcome(e);
  if (e.kind === 'skipped') return [h('span', { class: 'skipped' }, `Skipped: ${e.reason}`)];
  if (e.kind === 'not_run') return [h('span', { class: 'bad' }, `Did not run: ${e.reason}`)];
  const out = [];
  if (e.trigger) out.push(h('span', null, e.trigger));
  if (o === 'live') out.push(h('span', null, 'Running now'));
  else if (o === 'needs') {
    out.push(h('span', { class: 'needs' }, `Refused ${plural(e.refused.length, 'thing')}: nobody was there to say yes`));
    out.push(h('ul', { class: 'sd-refused' }, e.refused.map((r) => h('li', null, r))));
    if (e.answer) out.push(h('span', null, `${STATUS[e.status] || e.status}: ${e.answer}`));
  } else if (o === 'bad') out.push(h('span', { class: 'bad' }, `${STATUS[e.status] || e.status}${e.answer ? `: ${e.answer}` : ''}`));
  else out.push(h('span', null, `${STATUS[e.status] || e.status}${e.answer ? `: ${e.answer}` : ''}`));
  return out;
}

/** One entry. `named`: show whose run it is (History) or not (the open schedule's list). */
function entryRow(e, named = true) {
  const o = outcome(e), d = new Date(e.at);
  const kids = [h('span', { class: `sd-dot ${o}` }),
    h('span', { class: 'sd-h-time' }, named ? hm(d) : at(e.at)),
    h('span', { class: 'sd-h-what' },
      named ? h('b', null, e.goal || srcName(e.id)) : null,
      ...said(e),
      named && e.source !== 'schedule' ? h('span', { class: 'sd-h-src' }, e.source === 'automation' ? 'Automation' : e.id.startsWith('auto-') ? 'Removed automation' : 'One-time or deleted schedule') : null),
    e.session ? icon('chevronRight') : h('span')];
  return e.session
    ? h('button', { class: `sd-h${named ? '' : ' compact'}`, type: 'button', title: 'Open this run', onclick: () => openTask(e.session, { focus: true }) }, ...kids)
    : h('div', { class: `sd-h${named ? '' : ' compact'} still` }, ...kids);
}

function drawFilters() {
  if (!hist) return clear(el.list, histFailed ? errorBox(`History could not be loaded. ${histFailed}`, loadHistory) : skeleton(4));
  const count = (out, src) => hist.entries.filter((e) => passes(e, out, src)).length;
  const row = (label, n, on_, click, cls = '') => h('button', { class: `sd-f${on_ ? ' on' : ''}`, type: 'button', 'aria-pressed': String(on_), onclick: click },
    cls ? h('span', { class: `sd-dot ${cls}` }) : null, h('span', { class: 'sd-f-t' }, label), h('span', { class: 'sd-f-n' }, String(n)));
  const ids = [...new Set([...Object.keys(hist.sources), ...hist.entries.map((e) => e.id)])]
    .filter((id) => hist.entries.some((e) => e.id === id))
    .sort((a, b) => count('all', b) - count('all', a));
  clear(el.list,
    OUTS.map(([k, t]) => row(t, count(k, filt.src), filt.out === k, () => { filt.out = k; render(); }, k === 'all' ? '' : k)),
    ids.length > 1 || filt.src ? h('h3', { class: 'sd-f-head' }, 'By schedule') : null,
    ids.length > 1 || filt.src ? [row('Every schedule', count(filt.out, null), !filt.src, () => { filt.src = null; render(); }),
      ...ids.map((id) => row(srcName(id), count(filt.out, id), filt.src === id, () => { filt.src = filt.src === id ? null : id; render(); }))] : null);
}

/** The last 30 days, one square each, coloured by that day's worst outcome. */
function strip(entries) {
  const by = {};
  for (const e of entries) {
    const k = dayKey(new Date(e.at));
    const o = outcome(e);
    (by[k] = by[k] || { worst: o, n: {} }).n[o] = (by[k].n[o] || 0) + 1;
    if (ORDER[o] > ORDER[by[k].worst]) by[k].worst = o;
  }
  const words = { ok: 'done', needs: 'needed you', bad: 'failed', skipped: 'skipped', live: 'running' };
  const cells = [];
  for (let i = 29; i >= 0; i--) {
    const d = new Date(); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - i);
    const day = by[dayKey(d)];
    const tip = `${dayName(d)}: ${day ? Object.entries(day.n).map(([o, n]) => `${n} ${words[o]}`).join(', ') : 'nothing ran'}`;
    cells.push(h('span', { class: `sd-cell ${day ? day.worst : 'none'}`, title: tip, role: 'img', 'aria-label': tip }));
  }
  return h('div', { class: 'sd-strip' }, h('div', { class: 'sd-cells' }, cells),
    h('div', { class: 'sd-strip-ends' }, h('span', null, '30 days ago'), h('span', null, 'Today')));
}

function drawHistory() {
  if (!el.right) return;
  if (!hist) return clear(el.right, histFailed ? null : skeleton(5));
  const month = Date.now() - 30 * 864e5;
  const recent = hist.entries.filter((e) => passes(e, 'all') && new Date(e.at) >= month);
  const n = (o) => recent.filter((e) => outcome(e) === o).length;
  const ran = recent.filter((e) => e.kind === 'run').length;
  const totals = [plural(ran, 'run'), n('needs') && `${n('needs')} needed you`, n('bad') && `${n('bad')} failed or did not run`, n('skipped') && `${n('skipped')} skipped`].filter(Boolean);
  const shown = hist.entries.filter((e) => passes(e));
  const title = filt.src ? srcName(filt.src) : 'History';
  if (!hist.entries.length) {
    const next = (rows || []).map((s) => s.next).filter(Boolean).sort()[0];
    return clear(el.right, h('div', { class: 'sd-empty' },
      h('h2', { class: 'sd-big' }, 'No scheduled runs yet.'),
      h('p', { class: 'muted' }, next ? `Every run, skip and refusal will be listed here. The next run is ${at(next)}.` : 'Every run, skip and refusal of your schedules and automations will be listed here.'),
      (rows || []).length ? null : button('New schedule', () => { tab = 'schedules'; pick = 'new'; render(); }, { kind: 'primary', icon: 'plus' })));
  }
  const groups = [];
  for (const e of shown) {
    const name = dayName(new Date(e.at));
    if (!groups.length || groups[groups.length - 1].name !== name) groups.push({ name, items: [] });
    groups[groups.length - 1].items.push(e);
  }
  clear(el.right,
    h('h2', { class: 'sd-big' }, title),
    h('p', { class: 'sd-sum' }, `Last 30 days: ${totals.join(', ')}.`),
    strip(hist.entries.filter((e) => passes(e, 'all'))),
    shown.length ? groups.map((g) => h('section', { class: 'sd-day', 'aria-label': g.name }, h('h3', null, g.name), g.items.map((e) => entryRow(e))))
      : h('p', { class: 'muted' }, 'Nothing here with this filter.',
        h('button', { class: 'sd-link', type: 'button', onclick: () => { filt.out = 'all'; filt.src = null; render(); } }, 'Show everything')));
}

function empty() {
  return h('div', { class: 'sd-empty' },
    h('h2', { class: 'sd-big' }, 'Nothing runs on its own yet.'),
    h('p', { class: 'muted' }, 'Give cuse a job to repeat: every morning, every weekday evening, once next week. It runs on this PC while you are signed in, even with the app closed, and the result waits here.'),
    button('New schedule', () => { pick = 'new'; draft = null; render(); }, { kind: 'primary', icon: 'plus' }),
    h('div', { class: 'sd-ideas' }, IDEAS.map(([t, fill]) => h('button', { class: 'sd-idea', type: 'button', onclick: () => { pick = 'new'; draft = fill; render(); } }, t))));
}

async function setOn(s, on_) {
  try { await post(`/api/schedules/${enc(s.id)}/enabled`, { on: !!on_ }); } catch (e) { toast(e.message, 'error'); }
  load();
}

async function runNow(s) {
  try {
    await startTask({ goal: s.goal, mode: s.mode, workdir: s.workdir, toolsets: s.toolsets || undefined });
  } catch (e) { toast(e.message, 'error'); }
}

// --- the form ---

function form(s) {
  const d = s || draft || {};
  // An open schedule shows its next start (a one-time one its own); a new one starts with nothing picked.
  const start = !s ? null : s.every === 'once' ? new Date(s.run_at) : nextRuns(s, 1)[0];
  const opt = {
    mode: SMODES.some(([k]) => k === d.mode) ? d.mode : 'ask', workdir: d.workdir || '',
    active_from: d.active_from || '', active_to: d.active_to || '', skip_on_battery: !!d.skip_on_battery,
  };
  let when = null;
  const goal = h('textarea', { class: 'input sd-goal', rows: 3, 'aria-label': 'What should happen', placeholder: 'What should cuse do when it runs?', spellcheck: 'true' });
  goal.value = d.goal || '';
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  // When: a day, a time, and how it repeats. Nothing is guessed: both are picked by the person.
  const read = h('p', { class: 'sd-read', 'aria-live': 'polite' });
  const time = h('input', { class: 'input sd-at', type: 'time', value: start ? hm(start) : d.time || '', 'aria-label': 'Time' });
  const repeat = createSelect('Repeat', REPEATS, d.every || 'once', { cls: 'input' });
  const cal = calendar('Day', start ? dayKey(start) : '', () => update());
  function update() {
    when = pickedWhen(cal.value, time.value, repeat.value);
    const runs = nextRuns(when, 3);
    if (!when) clear(read, cal.value ? 'Set a time.' : time.value ? 'Pick a day.' : 'Pick a day and a time.');
    else if (!runs.length) clear(read, h('span', { class: 'bad' }, 'That time has passed.'));
    else clear(read, runs.map((t, i) => h('span', { class: i ? '' : 'first' }, at(t.toISOString()))));
  }
  time.addEventListener('input', update);
  repeat.addEventListener('change', update);
  const mode = createSelect('Mode', SMODES.map(([k, t, hint]) => [k, t, hint]), opt.mode, { cls: 'input' });
  const spaces = state.workspaces || [];
  const wsOpts = spaces.map((w) => [w.folder, w.name, w.folder]);
  if (opt.workdir && !spaces.some((w) => wsKey(w.folder) === wsKey(opt.workdir))) wsOpts.unshift([opt.workdir, wsName(opt.workdir), opt.workdir]);
  const ws = wsOpts.length ? createSelect('In', wsOpts, opt.workdir || wsOpts[0][0], { cls: 'input' }) : null;
  const hoursOn = h('input', { type: 'checkbox', checked: !!opt.active_from });
  const from = h('input', { class: 'input sd-time', type: 'time', value: opt.active_from || '09:00', 'aria-label': 'From' });
  const to = h('input', { class: 'input sd-time', type: 'time', value: opt.active_to || '18:00', 'aria-label': 'To' });
  const battery = h('input', { type: 'checkbox', checked: opt.skip_on_battery });
  const syncHours = () => { from.disabled = to.disabled = !hoursOn.checked; };
  hoursOn.addEventListener('change', syncHours); syncHours();
  const field = (label, ...ctl) => h('div', { class: 'sd-field' }, h('span', { class: 'sd-label' }, label), ...ctl);
  const save = button(s ? 'Save' : 'Schedule', async () => {
    const wrong = (text, el_) => { err.textContent = text; err.hidden = false; el_?.focus(); };
    update();                                    // the clock has moved on since the last pick
    if (!cal.value) return wrong('Pick the day it should run.', cal.querySelector('.cal-day[tabindex="0"]'));
    if (!time.value) return wrong('Set the time it should run.', time);
    if (!nextRuns(when, 1).length) return wrong('That time has passed. Pick a later one.', time);
    if (!goal.value.trim()) return wrong('Write what should happen.', goal);
    const body = {
      goal: goal.value.trim(), every: when.every, mode: mode.value, workdir: ws ? ws.value : undefined,
      at: when.at || null, day: when.day, run_at: when.run_at, starts: when.starts,
      active_from: hoursOn.checked ? from.value : null, active_to: hoursOn.checked ? to.value : null,
      skip_on_battery: battery.checked,
    };
    save.disabled = true; err.hidden = true;
    try {
      const r = s ? await put(`/api/schedules/${enc(s.id)}`, body) : await post('/api/schedules', body);
      pick = r.id || (s && s.id); editing = null; draft = null;
      toast(s ? 'Schedule saved.' : 'Scheduled.');
      await load();
    } catch (e) { err.textContent = e.message; err.hidden = false; save.disabled = false; }
  }, { kind: 'primary' });
  const cancel = button('Cancel', () => { editing = null; draft = null; pick = s ? s.id : null; render(); }, { kind: 'quiet' });
  update();
  requestAnimationFrame(() => cal.querySelector('.cal-day[tabindex="0"]')?.focus());
  return h('form', { class: 'sd-form', onsubmit: (ev) => ev.preventDefault() },
    h('h2', { class: 'sd-big' }, s ? 'Edit schedule' : 'New schedule'),
    h('section', { class: 'sd-block' },
      h('div', { class: 'sd-when' }, field('Day', cal),
        h('div', { class: 'sd-when-side' }, field('Time', time), field('Repeat', repeat), field('Next', read)))),
    h('section', { class: 'sd-block' }, field('What should happen', goal)),
    h('section', { class: 'sd-block' },
      h('div', { class: 'sd-row' }, field('Mode', mode), ws ? field('In', ws) : null),
      h('div', { class: 'sd-checks' },
        h('label', { class: 'sd-check' }, hoursOn, 'Only between', from, 'and', to),
        h('label', { class: 'sd-check' }, battery, 'Skip when on battery')),
      h('p', { class: 'sd-quiet' }, 'Nobody is there to say yes when it runs: anything that would ask you is refused, and the run lists what it skipped.')),
    err,
    h('div', { class: 'sd-acts' }, h('span', { class: 'sd-sp' }), cancel, save));
}
