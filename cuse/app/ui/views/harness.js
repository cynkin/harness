// The Harness workspace on real data (docs/designs/app-controls.md, section 2): session end
// events and the bench's result files, through /api/harness/*. Nothing here is a constant.
import { createSelect } from '../ui/select.js';
import { h, clear, button, statusDot, STATUS, duration, money, count, clockTime, shortDate, toMs, copyText } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, base } from '../store.js';
import { get, post, enc } from '../api.js';
import { toast, refreshSessions, openTask } from '../app.js';
import { confirmSheet, openPreview } from './sheets.js';
import { skeleton, errorBox } from './run.js';

const TABS = [['overview', 'Overview', 'gauge'], ['suites', 'Test sets', 'list'], ['runs', 'Test runs', 'clock'], ['traces', 'Traces', 'branch']];
let el = {};
let days = 30;
let token = 0;                       // a newer render wins over a slower older fetch

export function mountHarness(main) {
  el.root = h('section', { class: 'harness', hidden: true, 'aria-label': 'Statistics' });
  main.append(el.root);
  on(['view', 'harnessTab', 'trace'], render);
}

let drawn = '';
function render(st, keys) {
  const active = base() === 'harness';
  el.root.hidden = !active;
  if (!active) { drawn = ''; return; }
  let tab = state.harnessTab || 'overview';
  if (!TABS.some(([k]) => k === tab)) tab = 'overview';
  // Settings opening or closing over Harness changes nothing here.
  const key = `${tab}|${JSON.stringify(state.trace)}`;
  if (keys && [...keys].every((k) => k === 'view') && drawn === key) return;
  drawn = key;
  const navLinks = h('nav', { class: 'harness-links', 'aria-label': 'Statistics sections' }, TABS.map(([key, label, name]) =>
    h('button', { class: `harness-link${tab === key ? ' on' : ''}`, type: 'button', onclick: () => set({ harnessTab: key }), 'aria-current': tab === key ? 'page' : null }, icon(name), label)));
  navLinks.addEventListener('keydown', (ev) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(ev.key)) return;
    const keys = TABS.map(([key]) => key);
    const at = Math.max(0, keys.indexOf(tab));
    const next = ev.key === 'Home' ? 0 : ev.key === 'End' ? keys.length - 1 : (at + (ev.key === 'ArrowDown' ? 1 : keys.length - 1)) % keys.length;
    ev.preventDefault(); set({ harnessTab: keys[next] }); requestAnimationFrame(() => navLinks.querySelectorAll('button')[next]?.focus());
  });
  el.page = h('div', { class: 'harness-page' }, skeleton(6));
  clear(el.root,
    h('aside', { class: 'harness-nav' },
      navLinks),
    h('div', { class: 'harness-scroll' }, el.page));
  const mine = ++token;
  const fill = (...parts) => { if (mine === token && base() === 'harness') clear(el.page, ...parts); };
  ({ overview: overviewPage, suites: suitesPage, runs: runsPage, traces: tracesPage })[tab](fill).catch((e) => fill(errorBox(e.message, render)));
}

// --- small parts ---

const meta = (text) => h('span', { class: 'harness-meta' }, text);
const tag = (text, cls = '') => h('span', { class: `harness-tag ${cls}`.trim() }, text);
const pct = (x) => (x == null ? '—' : `${(x * 100).toFixed(x === 1 || x === 0 ? 0 : 1)}%`);
const panelHead = (title, detail, action) => h('div', { class: 'panel-head' }, h('div', null, h('h2', null, title), detail ? h('span', null, detail) : null), action || null);
const pageHead = (eyebrow, title, copy, action) => h('header', { class: 'harness-head' }, // The eyebrow line restated the title; the section name and one line of copy are enough.
  h('div', null, h('h1', null, title), h('p', { class: 'muted' }, copy)), action ? h('div', { class: 'harness-head-action' }, action) : null);
const metric = (label, value, detail) => h('article', { class: 'harness-metric' }, h('span', null, label), h('strong', null, value), h('small', null, detail));
// One span per cell: bare adjacent strings would merge into a single grid cell.
const headRow = (...cells) => h('div', { class: 'harness-tr table-head', role: 'row' }, cells.map((c) => h('span', { role: 'columnheader' }, c)));
const note = (text) => h('div', { class: 'harness-notice' }, icon('info'), h('span', null, text));
const passTag = (p) => (p === true ? tag('Pass', 'good') : p === false ? tag('Fail', 'bad') : tag('Skipped', 'quiet'));
const openRun = (id) => openTask(id, { focus: true });

// --- Overview ---

async function overviewPage(fill) {
  const o = await get(`/api/harness/overview?days=${days}`);
  const picker = createSelect('Period', [7, 30, 90].map((d) => [String(d), `Last ${d} days`]), String(days), { cls: 'input small-select' });
  picker.addEventListener('change', () => { days = +picker.value; render(); });
  const trend = o.trend || [];
  const chart = trend.length
    ? h('div', { class: 'chart-area', role: 'img', 'aria-label': `Runs finished as done per day, ${trend.length} days with runs` },
      h('div', { class: 'chart-axis', 'aria-hidden': 'true' }, ['100%', '75%', '50%', '25%'].map((t) => h('span', null, t))),
      h('div', { class: 'chart-bars' }, trend.map((d, i) => {
        const rate = d.runs ? d.done / d.runs : 0;
        return h('span', { class: i === trend.length - 1 ? 'latest' : '', style: `height:${Math.max(2, rate * 100).toFixed(1)}%`, title: `${d.day}: ${d.done} of ${d.runs} done` });
      })))
    : h('p', { class: 'empty' }, 'No run ended in this period.');
  const labels = trend.length ? h('div', { class: 'chart-labels', 'aria-hidden': 'true' },
    [trend[0], trend.length > 2 ? trend[Math.floor(trend.length / 2)] : null, trend.length > 1 ? trend[trend.length - 1] : null].filter(Boolean).map((d) => h('span', null, d.day.slice(5)))) : null;
  const g = o.gates || { rows: [] };
  const gates = g.set
    ? h('div', { class: 'gate-list' }, g.rows.map((r) => h('div', { class: 'gate-row' },
      h('span', { class: `gate-indicator ${r.ok === true ? 'ok' : r.ok === false ? 'bad' : ''}` }),
      h('span', null, `${r.label} ${r.how} ${r.key === 'median_seconds' ? duration(r.limit) : pct(r.limit)}`),
      h('strong', null, r.value == null ? 'no data' : r.key === 'median_seconds' ? duration(r.value) : pct(r.value)))),
      h('p', { class: 'small muted' }, g.run ? `Compared with test run ${g.run}.` : 'No test run to compare with yet.'))
    : h('p', { class: 'small muted' }, 'No targets are set. Add a [harness.gates] table to cuse.toml with pass_rate, false_claim_rate or median_seconds.');
  fill(
    pageHead('Every run, measured', 'Overview', 'From the end of each run on this PC and the latest test run.', picker),
    h('section', { class: 'harness-kpis', 'aria-label': 'Measures' },
      metric('Done', pct(o.pass_rate), `${o.done} of ${o.total} runs`),
      metric('Checked and agreed', String(o.verified), `of ${o.total} runs`),
      metric('Finishes refused', String(o.refused), 'runs whose result the check refused at least once'),
      metric('Median time', o.median_seconds == null ? '—' : duration(o.median_seconds), o.median_cost == null ? 'no cost recorded' : `median cost ${money(o.median_cost)}`)),
    h('div', { class: 'harness-grid overview-grid' },
      h('section', { class: 'harness-panel harness-chart' }, panelHead('Done per day', `${trend.length} day${trend.length === 1 ? '' : 's'} with runs`), chart, labels),
      h('section', { class: 'harness-panel' }, panelHead('Targets', 'Compared with the last test run'), gates)),
    h('section', { class: 'harness-panel' }, panelHead('Latest runs', 'Open one to see its steps'),
      o.recent?.length ? h('div', { class: 'compact-list' }, o.recent.map((r) => h('button', { class: 'compact-run', type: 'button', onclick: () => openRun(r.session) },
        statusDot(r.status), h('span', null, h('strong', { class: 'mono' }, r.session), h('small', null, STATUS[r.status] || r.status)),
        r.verified === 'yes' ? tag('Agreed', 'good') : tag('Not checked', 'quiet'), h('small', null, r.seconds != null ? duration(r.seconds) : ''))))
        : h('p', { class: 'empty' }, 'No run ended in this period.')));
}

// --- Suites ---

async function suitesPage(fill) {
  const data = await get('/api/harness/suites');
  const head = pageHead('Tests', 'Test sets', 'Sets of test tasks (bench/harness_tasks.toml), each with its last result.');
  if (data.note) return fill(head, note(data.note));
  fill(head,
    data.running ? note('A test set is running. Its result appears under Test runs when it finishes.') : null,
    h('section', { class: 'harness-panel harness-table-wrap', 'aria-label': 'Suites' },
      h('div', { class: 'table-toolbar' }, h('span', { class: 'small muted' }, `${data.suites.length} test sets`)),
      h('div', { class: 'harness-table', role: 'table' },
        headRow('Suite', 'Tasks', 'Needs', 'Last result', 'Last run', ''),
        data.suites.map((s) => h('div', { class: 'harness-tr', role: 'row' },
          h('div', { class: 'suite-name' }, h('span', { class: `suite-dot ${s.last ? 'ready' : 'idle'}` }), h('strong', null, s.name)),
          meta(`${s.count} task${s.count === 1 ? '' : 's'}`),
          meta(s.browser ? 'A browser' : 'Files only'),
          s.last ? tag(`${s.last.passed} / ${s.last.ran} · ${pct(s.last.pass_rate)}`, s.last.pass_rate === 1 ? 'good' : 'quiet') : tag('Not run', 'quiet'),
          meta(s.last ? s.last.date : '—'),
          button('Run', () => askToRun(s), { kind: 'quiet small', icon: 'play', disabled: data.running, 'aria-label': `Run the ${s.name} test set` }))))));
}

function askToRun(s) {
  confirmSheet({
    title: `Run the ${s.name} test set?`,
    lines: [
      `${s.count} task${s.count === 1 ? '' : 's'}, each a real run with the models in your settings.`,
      s.estimate != null ? `The last run of these tasks cost ${money(s.estimate)}.` : 'There is no earlier run of these tasks to estimate the cost from.',
      s.browser ? 'Some tasks open a hidden browser.' : 'The tasks work only on files in their own scratch folders.',
    ],
    confirm: 'Run the tests',
    onConfirm: async () => {
      await post(`/api/harness/suites/${enc(s.name)}/run`);
      toast(`The ${s.name} test set has started.`);
      render();
    },
  });
}

// --- Runs ---

let picked = null;                   // the bench run whose tasks are shown

async function runsPage(fill) {
  const data = await get('/api/harness/runs');
  const head = pageHead('Tests', 'Test runs', 'Stored results, newest first. Pick one to see its tasks, or compare two.');
  if (data.note) return fill(head, note(data.note));
  if (!data.runs.length) return fill(head, h('p', { class: 'empty' }, 'The results of a test set appear here once you run one from Test sets.'));
  const detail = h('section', { class: 'harness-panel', 'aria-label': 'Tasks of the picked run' });
  const showRun = async (id) => {
    picked = id;
    clear(detail, skeleton(4));
    try {
      const r = await get(`/api/harness/runs/${enc(id)}`);
      clear(detail, panelHead(`Run ${r.id}`, `${r.passed} of ${r.ran} passed · ${money(r.cost)} · ${duration(r.seconds)}`),
        h('div', { class: 'harness-table', role: 'table' },
          headRow('Task', 'Result', 'Status', 'Steps', 'Time', ''),
          r.rows.map((t) => h('div', { class: 'harness-tr', role: 'row', title: t.reason || '' },
            h('strong', { class: 'mono' }, t.task), passTag(t.passed), meta(STATUS[t.status] || t.status), meta(String(t.steps ?? '—')),
            meta(t.seconds != null ? duration(t.seconds) : '—'),
            t.session ? button('Open trace', () => set({ view: 'harness', harnessTab: 'traces', trace: { session: t.session, seq: null } }), { kind: 'quiet small', icon: 'branch' }) : h('span')))));
    } catch (e) { clear(detail, errorBox(e.message)); }
  };
  const options = data.runs.map((r) => [r.id, r.date, r.sets.join(', ')]);
  const a = createSelect('First run', options, options[0]?.[0]);
  const b = createSelect('Second run', options, options[0]?.[0]);
  if (data.runs.length > 1) a.value = data.runs[1].id;
  b.value = data.runs[0].id;
  const diff = h('div', { class: 'compare-result' });
  const compare = async () => {
    clear(diff, skeleton(2));
    try {
      const c = await get(`/api/harness/compare?a=${enc(a.value)}&b=${enc(b.value)}`);
      const side = (x) => (x ? `${x.passed === true ? 'pass' : x.passed === false ? 'fail' : 'skipped'}, ${STATUS[x.status] || x.status}, ${x.steps} steps` : 'not in this run');
      clear(diff, c.changed.length
        ? h('div', { class: 'harness-table', role: 'table' }, headRow('Task', 'First', 'Second'),
          c.changed.map((t) => h('div', { class: 'harness-tr', role: 'row' }, h('strong', { class: 'mono' }, t.task), meta(side(t.a)), meta(side(t.b)))))
        : h('p', { class: 'empty' }, 'No task changed between these two runs.'));
    } catch (e) { clear(diff, errorBox(e.message)); }
  };
  fill(head,
    h('section', { class: 'harness-panel harness-table-wrap', 'aria-label': 'Test runs' },
      h('div', { class: 'harness-table runs-table', role: 'table' },
        headRow('Run', 'Sets', 'Passed', 'Pass rate', 'Time', 'Cost'),
        data.runs.map((r) => h('button', { class: `harness-tr run-row${picked === r.id ? ' on' : ''}`, type: 'button', onclick: (ev) => {
          ev.currentTarget.parentElement.querySelectorAll('.run-row').forEach((x) => x.classList.remove('on'));
          ev.currentTarget.classList.add('on'); showRun(r.id);
        } },
          h('strong', null, r.date), meta(r.sets.join(', ')), meta(`${r.passed} / ${r.ran}`), tag(pct(r.pass_rate), r.pass_rate === 1 ? 'good' : 'quiet'),
          meta(duration(r.seconds)), meta(money(r.cost)))))),
    detail,
    h('section', { class: 'harness-panel', 'aria-label': 'Compare two runs' }, panelHead('Compare two runs', 'Tasks whose result changed'),
      h('div', { class: 'compare-bar' }, a, b, button('Compare', compare, { kind: 'quiet', icon: 'branch' })), diff));
  if (picked && data.runs.some((r) => r.id === picked)) showRun(picked);
  else clear(detail, h('p', { class: 'empty' }, 'Pick a run above to see its tasks.'));
}

// --- Traces ---

const KIND = { tool: 'Tool', assistant: 'Model', user: 'You', approval: 'Gate', verify: 'Check', end: 'End', reminder: 'Note',
  compaction: 'Compaction', checkpoint: 'Checkpoint', pause: 'Pause', fork: 'Rewind', start: 'Start', system: 'System', retry: 'Retry' };

function title(e) {
  if (e.type === 'tool') return e.name || 'tool';
  if (e.type === 'assistant') return (e.message?.tool_calls || []).map((c) => c.function?.name).join(', ') || 'reply';
  if (e.type === 'approval') return `${e.tool || ''}: ${e.verdict || ''}${e.answer ? ` → ${e.answer}` : ''}`;
  if (e.type === 'verify') return e.ok ? 'agreed' : 'refused';
  if (e.type === 'end') return STATUS[e.status] || e.status || '';
  if (e.type === 'checkpoint') return e.label || '';
  if (e.type === 'pause') return e.on ? 'paused' : 'resumed';
  return '';
}

async function tracesPage(fill) {
  if (!state.sessions.length) await refreshSessions();
  const sessions = state.sessions;
  const head = (picker) => pageHead('One run, every event', 'Traces', 'Each event of a run with its time and tokens; pick one to see what went in and came out.', picker);
  if (!sessions.length) return fill(head(), h('p', { class: 'empty' }, 'No runs yet.'));
  const sid = state.trace?.session || state.current || sessions[0].id;
  const picker = createSelect('Run', (sessions.some((s) => s.id === sid) ? sessions : [{ id: sid, goal: sid }, ...sessions]).slice(0, 200).map((s) =>
    [s.id, (s.goal || s.id).slice(0, 90), `${STATUS[s.status] || s.status || ''} · ${s.id.slice(0, 15)}`]), sid, { cls: 'input trace-picker' });
  picker.addEventListener('change', () => set({ trace: { session: picker.value, seq: null } }));
  const res = await get(`/api/sessions/${enc(sid)}/events?after=-1`);
  const events = res.events || [];
  const t0 = events[0]?.t || 0;
  let seq = state.trace?.session === sid && state.trace?.seq != null ? state.trace.seq : null;
  if (seq == null) seq = (events.find((e) => e.type === 'tool') || events[0] || {}).seq;
  const detail = h('section', { class: 'harness-panel trace-detail', 'aria-live': 'polite' });
  const list = h('ol', null, events.map((e) => {
    const usage = e.usage ? (e.usage.prompt || 0) + (e.usage.completion || 0) : 0;
    const failed = e.ok === false || (e.type === 'verify' && !e.ok) || e.verdict === 'deny';
    return h('li', { class: e.seq === seq ? 'selected' : '', dataset: { seq: e.seq } },
      h('button', { class: 'trace-pick', type: 'button', onclick: () => pick(e.seq) },
        h('span', { class: `trace-node ${failed ? 'bad' : 'done'}` }, icon(failed ? 'alert' : 'dot')),
        h('div', null,
          h('strong', null, `${KIND[e.type] || e.type}${title(e) ? ` · ${title(e)}` : ''}`),
          h('span', null, [`+${duration(Math.max(0, (e.t || t0) - t0)) || '0 s'}`, e.seconds >= 0.05 ? `took ${duration(e.seconds)}` : '', usage ? `${count(usage)} tokens` : ''].filter(Boolean).join(' · ')))));
  }));
  function pick(n) {
    seq = n;
    list.querySelectorAll('li').forEach((li) => li.classList.toggle('selected', +li.dataset.seq === n));
    showDetail(events.find((e) => e.seq === n));
  }
  function showDetail(e) {
    if (!e) return clear(detail, h('p', { class: 'empty' }, 'Pick an event.'));
    const parts = [];
    if (e.args && Object.keys(e.args).length) parts.push(['Arguments', JSON.stringify(e.args, null, 2)]);
    if (e.type === 'tool') parts.push(['Result', typeof e.content === 'string' ? e.content : JSON.stringify(e.content, null, 2)]);
    if (e.type === 'assistant') parts.push(['Reply', JSON.stringify(e.message, null, 2)]);
    if (e.type === 'approval') parts.push(['Permission check', [e.verdict && `verdict: ${e.verdict}`, e.kind && `kind: ${e.kind}`, e.reason && `reason: ${e.reason}`, e.answer && `answer: ${e.answer}`].filter(Boolean).join('\n')]);
    if (e.type === 'verify') parts.push(['Result check', [`agreed: ${e.ok ? 'yes' : 'no'}`, e.reason && `reason: ${e.reason}`, e.facts && `facts:\n${e.facts}`].filter(Boolean).join('\n')]);
    if (['user', 'reminder', 'system'].includes(e.type)) parts.push(['Text', e.content || '']);
    if (e.type === 'end') parts.push(['Answer', e.answer || '']);
    const pic = e.data?.path && /\.(png|jpe?g|gif|webp)$/i.test(e.data.path) ? e.data.path : null;
    clear(detail,
      h('div', { class: 'trace-detail-head' },
        h('div', null, h('p', { class: 'harness-eyebrow' }, `Event ${e.seq} · ${e.t ? clockTime(toMs(e.t)) : ''}`), h('h2', null, `${KIND[e.type] || e.type}${title(e) ? ` · ${title(e)}` : ''}`)),
        e.ok === false ? tag('Failed', 'bad') : null),
      parts.map(([k, v]) => h('div', { class: 'trace-block' }, h('span', { class: 'label' }, k), h('pre', { class: 'mono code' }, String(v).slice(0, 20000)))),
      h('div', { class: 'trace-actions' },
        button('Copy event JSON', async () => {
          const copied = await copyText(JSON.stringify(e, null, 2));
          toast(copied ? 'Event JSON copied.' : 'Clipboard access is unavailable in this window.', copied ? '' : 'error');
        }, { kind: 'quiet', icon: 'copy' }),
        pic ? button('Show picture', () => openPreview(sid, pic), { kind: 'quiet', icon: 'eye' }) : null,
        button('Open the run', () => openRun(sid), { kind: 'quiet', icon: 'external' })));
  }
  // Today: the time alone (shortDate already gives the time for today); another day: date and time.
  const startedAt = (ms) => (new Date(ms).toDateString() === new Date().toDateString() ? clockTime(ms) : `${shortDate(ms)} ${clockTime(ms)}`);
  fill(head(picker),
    h('p', { class: 'small muted page-summary' }, [
      `${events.length} event${events.length === 1 ? '' : 's'}`,
      STATUS[res.status] || res.status || '',
      events[0]?.t ? `started ${startedAt(toMs(events[0].t))}` : '',
    ].filter(Boolean).join(' · ')),
    h('div', { class: 'trace-layout' }, h('section', { class: 'harness-panel trace-timeline' }, panelHead('Events', `${events.length}`), list), detail));
  showDetail(events.find((e) => e.seq === seq));
  requestAnimationFrame(() => list.querySelector('li.selected')?.scrollIntoView({ block: 'nearest' }));
}
