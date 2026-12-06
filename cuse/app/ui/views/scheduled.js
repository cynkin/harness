// Scheduled (docs/designs/scheduled-app.md): a place of its own beside the sidebar. The list on the
// left; on the right the open schedule (Run now, Edit, Turn off, Delete, its past runs), the form
// for a new or changed one, or the empty page. Schedules live in <home>/schedules.toml and each has
// its own system task (cuse/schedule.py); this page makes and changes them through /api/schedules.
import { h, clear, button, STATUS, toMs } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, base, MODES } from '../store.js';
import { get, post, put, del, enc } from '../api.js';
import { toast, startTask, openTask } from '../app.js';
import { confirmSheet } from './sheets.js';
import { skeleton, errorBox } from './run.js';
import { segmented } from '../ui/segmented.js';
import { createSelect } from '../ui/select.js';
import { wsKey, loadWorkspaces } from './nav.js';

const REPEAT = [['once', 'Once'], ['hour', 'Hourly'], ['day', 'Daily'], ['weekday', 'Weekdays'], ['week', 'Weekly']];
const DAYS = [['mon', 'Mon'], ['tue', 'Tue'], ['wed', 'Wed'], ['thu', 'Thu'], ['fri', 'Fri'], ['sat', 'Sat'], ['sun', 'Sun']];
const BAD = ['failed', 'gave_up', 'out_of_budget', 'error'];   // red; a stopped run is not a failure
const SMODES = MODES.filter(([k]) => k !== 'goal');          // never goal mode: nobody is there to read its yes
const IDEAS = ['Every morning, summarise the new files in Downloads into a note.',
  'Weekdays at 18:00, check the prices on my watch list and log them.',
  'Every Monday, tidy the desktop into folders by file type.'];

let el = {};
let pick = null;            // the open schedule's id, 'new', or null (the first one)
let editing = null;         // the id being edited, or null
let draft = null;           // fields to fill the form with (from New task's Schedule)
let paused = false;
let rows = null;            // the schedules as last loaded; null while loading
let failed = '';

/** Open Scheduled: on a schedule (id), on the form ('new', with `fill` from New task), or the list. */
export function openScheduled(where = null, fill = null) {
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
  on(['sessions'], () => { if (base() === 'scheduled' && pick !== 'new' && !editing) drawRight(); });
  load();
}

async function load() {
  try {
    const [list, p] = await Promise.all([get('/api/schedules'), get('/api/schedule-pause').catch(() => ({ paused: false }))]);
    rows = list; paused = !!p.paused; failed = '';
    set({ schedules: list });
  } catch (e) { failed = e.message; rows = rows || null; }
  if (base() === 'scheduled') render();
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
/** The next start, as cuse/schedule.py's next_run (for the form's preview before it is saved). */
function nextRun(f) {
  const now = new Date(); now.setSeconds(0, 0);
  if (f.every === 'once') { const t = new Date(f.run_at); return t > now ? t : null; }
  if (f.every === 'hour') { const t = new Date(now); t.setMinutes(0); t.setHours(t.getHours() + 1); return t; }
  const [hh, mm] = String(f.at || '').split(':').map(Number);
  if (Number.isNaN(hh)) return null;
  for (let ahead = 0; ahead < 8; ahead++) {
    const t = new Date(now); t.setDate(t.getDate() + ahead); t.setHours(hh, mm, 0, 0);
    const wd = (t.getDay() + 6) % 7;                 // 0 = Monday, as Python
    const ok = f.every === 'day' || (f.every === 'weekday' && wd < 5) || (f.every === 'week' && DAYS[wd][0] === (f.day || 'mon'));
    if (t > now && ok) return t;
  }
  return null;
}
const lastLine = (s) => {
  if (!s.last) return null;
  const run = (state.sessions || []).find((x) => x.id === s.last.id);
  const when = run ? at(toMs(run.started)) : '';
  if (s.last.refused) return h('span', { class: 'sd-st needs' }, h('span', { class: 'sd-dot needs' }), 'Last run refused something');
  if (BAD.includes(s.last.status)) return h('span', { class: 'sd-st bad' }, h('span', { class: 'sd-dot bad' }), `Last run: ${STATUS[s.last.status] || s.last.status}`);
  return h('span', { class: 'sd-st' }, h('span', { class: 'sd-dot ok' }), when ? `Done ${when}` : 'Last run done');
};

// --- the place ---

function render() {
  if (!el.root) return;
  const head = h('div', { class: 'sd-head' }, h('h1', null, 'Scheduled'), h('span', { class: 'sd-sp' }),
    rows && rows.length ? button('New', () => { pick = 'new'; editing = null; draft = null; render(); }, { kind: 'primary', icon: 'plus' }) : null);
  el.list = h('div', { class: 'sd-list', role: 'list' });
  el.right = h('div', { class: 'sd-right' });
  const pauseSw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: !paused, 'aria-label': 'Scheduled runs are on',
    onchange: async () => {
      try { paused = !!(await put('/api/schedule-pause', { paused: !pauseSw.checked })).paused; } catch (e) { toast(e.message, 'error'); }
      load();
    } });
  const foot = rows && rows.length ? h('label', { class: 'sd-pause' }, pauseSw,
    h('span', null, paused ? 'Scheduled runs are paused: none starts until you turn this on.' : 'Scheduled runs are on')) : null;
  clear(el.root,
    h('div', { class: 'sd-left' }, head, el.list, foot),
    h('div', { class: 'sd-scroll' }, el.right));
  drawList();
  drawRight();
}

function drawList() {
  if (failed && !rows) return clear(el.list, errorBox(`Schedules could not be loaded. ${failed}`, load));
  if (!rows) return clear(el.list, skeleton(3));
  if (!rows.length) return clear(el.list);
  const open = current();
  clear(el.list, rows.map((s) => {
    const sw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: s.enabled !== false,
      'aria-label': `${s.enabled !== false ? 'Turn off' : 'Turn on'}: ${s.goal}`, onclick: (ev) => ev.stopPropagation(),
      onchange: () => setOn(s, sw.checked) });
    return h('div', { class: `sd-item${open && open.id === s.id && pick !== 'new' ? ' on' : ''}${s.enabled === false ? ' off' : ''}`, role: 'listitem' },
      h('button', { class: 'sd-pick', type: 'button', onclick: () => { pick = s.id; editing = null; render(); }, 'aria-current': open && open.id === s.id ? 'true' : null },
        h('b', null, s.goal),
        h('span', { class: 'sd-meta' },
          h('span', { class: 'sd-when' }, repeats(s)),
          h('span', null, modeName(s.mode)),
          h('span', null, `in ${wsName(s.workdir)}`),
          s.enabled === false ? h('span', null, 'Off') : lastLine(s),
          s.enabled !== false && s.next ? h('span', null, `Next ${at(s.next)}`) : null)),
      sw);
  }));
}

const current = () => (rows || []).find((s) => s.id === pick) || (pick === 'new' ? null : (rows || [])[0]) || null;

function drawRight() {
  if (!el.right) return;
  if (!rows) return clear(el.right, failed ? null : skeleton(4));
  if (pick === 'new' || editing) return clear(el.right, form(editing ? rows.find((s) => s.id === editing) : null));
  if (!rows.length) return clear(el.right, empty());
  const s = current();
  if (!s) return clear(el.right, empty());
  const runs = (state.sessions || []).filter((x) => x.scheduled === s.id).sort((a, b) => b.started - a.started);
  const off = s.enabled === false;
  clear(el.right,
    h('h2', { class: 'sd-big' }, s.goal),
    h('div', { class: 'sd-facts' },
      h('span', null, h('b', null, repeats(s)), 'repeat'),
      h('span', null, h('b', null, modeName(s.mode)), 'mode'),
      h('span', null, h('b', null, wsName(s.workdir)), 'workspace'),
      h('span', null, h('b', null, off ? 'Off' : paused ? 'Paused' : s.next ? at(s.next) : '—'), 'next run')),
    s.installed === false ? h('p', { class: 'sd-note' }, h('span', { class: 'sd-note-dot' }), h('span', null, 'Its Windows task is missing, so it will not start. Save it again (Edit, then Save) to make the task anew.')) : null,
    h('div', { class: 'sd-acts' },
      button('Run now', () => runNow(s), { kind: 'primary', icon: 'play', title: 'Start it now as a task, with you here to answer' }),
      button('Edit', () => { editing = s.id; render(); }, { icon: 'pencil' }),
      button(off ? 'Turn on' : 'Turn off', () => setOn(s, off)),
      h('span', { class: 'sd-sp' }),
      button('Delete', () => confirmSheet({
        title: 'Delete this schedule?', danger: true, confirm: 'Delete',
        lines: [s.goal, 'Its Windows task is removed too. Past runs stay in your tasks.'],
        onConfirm: async () => { await del(`/api/schedules/${enc(s.id)}`); pick = null; toast('Schedule deleted.'); await load(); },
      }), { kind: 'quiet deny' })),
    h('section', { class: 'sd-runs', 'aria-label': 'Past runs' },
      h('h3', null, 'Runs'),
      runs.length ? runs.map((r) => {
        const bad = BAD.includes(r.status);
        const refused = s.last && s.last.id === r.id && s.last.refused;
        return h('button', { class: 'sd-run', type: 'button', onclick: () => openTask(r.id, { focus: true }) },
          h('span', { class: `sd-dot ${refused ? 'needs' : bad ? 'bad' : 'ok'}` }),
          h('span', null, at(toMs(r.started))),
          h('span', { class: refused ? 'needs' : bad ? 'bad' : '' }, refused ? 'Refused something: nobody was there to say yes. Open it to see what.' : STATUS[r.status] || r.status),
          icon('chevronRight'));
      }) : h('p', { class: 'muted' }, off ? 'No runs yet. It is off.' : `No runs yet. The first is ${at(s.next) || 'not set'}.`)));
}

function empty() {
  return h('div', { class: 'sd-empty' },
    h('h2', { class: 'sd-big' }, 'Nothing runs on its own yet.'),
    h('p', { class: 'muted' }, 'Give cuse a job to repeat: every morning, every weekday evening, once next week. It runs on this PC while you are signed in, even with the app closed, and the result waits here.'),
    button('New schedule', () => { pick = 'new'; draft = null; render(); }, { kind: 'primary', icon: 'plus' }),
    h('div', { class: 'sd-ideas' }, IDEAS.map((t) => h('button', { class: 'sd-idea', type: 'button', onclick: () => { pick = 'new'; draft = { goal: t }; render(); } }, t))));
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
  const tomorrow = new Date(Date.now() + 864e5);
  const f = {
    goal: d.goal || '', every: d.every || 'day', at: d.at || '08:00', day: d.day || 'mon',
    run_at: d.run_at || `${tomorrow.getFullYear()}-${two(tomorrow.getMonth() + 1)}-${two(tomorrow.getDate())}T09:00`,
    mode: SMODES.some(([k]) => k === d.mode) ? d.mode : 'ask', workdir: d.workdir || '',
    active_from: d.active_from || '', active_to: d.active_to || '', skip_on_battery: !!d.skip_on_battery,
  };
  const goal = h('textarea', { class: 'input sd-goal', rows: 3, 'aria-label': 'What should happen', placeholder: 'What should happen, each time it runs?', spellcheck: 'true' });
  goal.value = f.goal;
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const preview = h('span', { class: 'sd-first' });
  const timeIn = h('input', { class: 'input sd-time', type: 'time', value: f.at, 'aria-label': 'At' });
  const dateIn = h('input', { class: 'input sd-time', type: 'datetime-local', value: f.run_at, 'aria-label': 'On' });
  const days = segmented('Day', DAYS, f.day, (v) => { f.day = v; update(); });
  const whenSlot = h('div', { class: 'sd-row' });
  const repeat = segmented('Repeat', REPEAT, f.every, (v) => { f.every = v; update(); });
  const mode = createSelect('Mode', SMODES.map(([k, t, hint]) => [k, t, hint]), f.mode, { cls: 'input' });
  const spaces = state.workspaces || [];
  const wsOpts = spaces.map((w) => [w.folder, w.name, w.folder]);
  if (f.workdir && !spaces.some((w) => wsKey(w.folder) === wsKey(f.workdir))) wsOpts.unshift([f.workdir, wsName(f.workdir), f.workdir]);
  const ws = wsOpts.length ? createSelect('In', wsOpts, f.workdir || wsOpts[0][0], { cls: 'input' }) : null;
  const hoursOn = h('input', { type: 'checkbox', checked: !!f.active_from });
  const from = h('input', { class: 'input sd-time', type: 'time', value: f.active_from || '09:00', 'aria-label': 'From' });
  const to = h('input', { class: 'input sd-time', type: 'time', value: f.active_to || '18:00', 'aria-label': 'To' });
  const battery = h('input', { type: 'checkbox', checked: f.skip_on_battery });
  const field = (label, ...ctl) => h('div', { class: 'sd-field' }, h('span', { class: 'sd-label' }, label), ...ctl);
  function update() {
    f.at = timeIn.value; f.run_at = dateIn.value;
    clear(whenSlot,
      f.every === 'once' ? field('On', dateIn) : f.every === 'hour' ? null : field('At', timeIn),
      f.every === 'week' ? field('Day', days) : null,
      field('Mode', mode), ws ? field('In', ws) : null);
    const next = nextRun(f);
    clear(preview, next ? ['First run ', h('b', null, at(next.toISOString()))] : f.every === 'once' ? 'That time has passed.' : '');
    from.disabled = to.disabled = !hoursOn.checked;
  }
  timeIn.addEventListener('input', update); dateIn.addEventListener('input', update);
  hoursOn.addEventListener('change', update);
  const save = button(s ? 'Save' : 'Schedule', async () => {
    const body = {
      goal: goal.value.trim(), every: f.every, mode: mode.value, workdir: ws ? ws.value : undefined,
      at: f.every === 'hour' || f.every === 'once' ? null : timeIn.value, day: f.every === 'week' ? f.day : undefined,
      run_at: f.every === 'once' ? dateIn.value : undefined,
      active_from: hoursOn.checked ? from.value : null, active_to: hoursOn.checked ? to.value : null,
      skip_on_battery: battery.checked,
    };
    if (!body.goal) { err.textContent = 'Write what should happen first.'; err.hidden = false; goal.focus(); return; }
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
  requestAnimationFrame(() => goal.focus());
  return h('form', { class: 'sd-form', onsubmit: (ev) => ev.preventDefault() },
    h('h2', { class: 'sd-big' }, s ? 'Edit schedule' : 'New schedule'),
    field('What should happen', goal),
    field('Repeat', repeat),
    whenSlot,
    h('p', { class: 'sd-note' }, h('span', { class: 'sd-note-dot' }), h('span', null, 'Nobody is there to say yes when it runs. Anything that would ask you is refused, and the run tells you what it skipped.')),
    h('div', { class: 'sd-checks' },
      h('label', { class: 'sd-check' }, hoursOn, 'Only between', from, 'and', to),
      h('label', { class: 'sd-check' }, battery, 'Skip when on battery')),
    err,
    h('div', { class: 'sd-acts' }, preview, h('span', { class: 'sd-sp' }), cancel, save));
}
