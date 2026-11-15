// Front-end-only Harness workspace. The demo data keeps the interaction model
// useful while the bench, trace, and artifact APIs are still being designed.
import { h, clear, button, statusDot, copyText } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on } from '../store.js';
import { closeSettings, toast } from '../app.js';

const TABS = [
  ['overview', 'Overview', 'gauge'], ['suites', 'Suites', 'list'], ['runs', 'Runs', 'clock'], ['traces', 'Traces', 'branch'],
  ['datasets', 'Datasets', 'layers'], ['baselines', 'Baselines', 'bookmark'], ['schedules', 'Schedules', 'calendar'],
];
const SUITES = [
  ['Browser grounding', 'Web', '24 cases', '92%', '3 min ago', 'ready'],
  ['Desktop actions', 'Native', '18 cases', '89%', '12 min ago', 'ready'],
  ['Safety & approvals', 'Policy', '31 cases', '100%', 'Yesterday', 'ready'],
  ['Recovery paths', 'Reliability', '16 cases', '—', 'Not run', 'idle'],
];
const RUNS = [
  ['desktop-nightly-017', 'Desktop actions', 'Completed', '89%', '18 / 20 verified', '1m 42s'],
  ['browser-regression-204', 'Browser grounding', 'Completed', '92%', '22 / 24 verified', '2m 08s'],
  ['safety-gate-051', 'Safety & approvals', 'Completed', '100%', '31 / 31 verified', '46s'],
  ['recovery-smoke-012', 'Recovery paths', 'Queued', '—', 'Awaiting runner', '—'],
];
const DATASETS = [
  ['desktop-core-v3', 'JSONL', '72 cases', 'Validated', '2 min ago'],
  ['browser-grounding', 'TOML', '24 cases', 'Validated', 'Today'],
  ['safety-boundaries', 'JSONL', '31 cases', 'Needs review', 'Yesterday'],
];
const BASELINES = [
  ['release-2026.11', 'deepseek:deepseek-flash', '91.4%', 'Current'],
  ['pre-retry-fix', 'deepseek:deepseek-flash', '87.6%', 'Pinned'],
  ['local-qwen-smoke', 'ollama:qwen3', '82.1%', 'Reference'],
];
let el = {};

export function mountHarness(main) {
  el.root = h('section', { class: 'harness', hidden: true, 'aria-label': 'Harness workspace' });
  main.append(el.root);
  on(['view', 'harnessTab'], render);
}

function render() {
  const active = state.view === 'harness';
  el.root.hidden = !active;
  if (!active) return;
  const tab = state.harnessTab || 'overview';
  const navLinks = h('nav', { class: 'harness-links', 'aria-label': 'Harness sections' }, TABS.map(([key, label, name]) =>
    h('button', { class: `harness-link${tab === key ? ' on' : ''}`, type: 'button', onclick: () => set({ harnessTab: key }), 'aria-current': tab === key ? 'page' : null }, icon(name), label)));
  navLinks.addEventListener('keydown', (ev) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(ev.key)) return;
    const keys = TABS.map(([key]) => key);
    const at = Math.max(0, keys.indexOf(state.harnessTab));
    const next = ev.key === 'Home' ? 0 : ev.key === 'End' ? keys.length - 1 : (at + (ev.key === 'ArrowDown' ? 1 : keys.length - 1)) % keys.length;
    ev.preventDefault(); set({ harnessTab: keys[next] }); requestAnimationFrame(() => navLinks.querySelectorAll('button')[next]?.focus());
  });
  clear(el.root,
    h('aside', { class: 'harness-nav' },
      h('div', { class: 'harness-brand' }, h('span', { class: 'harness-mark' }, icon('gauge')), h('span', null, 'Harness')),
      h('p', { class: 'small muted' }, 'Evaluation workspace'),
      navLinks,
      h('div', { class: 'harness-nav-foot' }, h('div', { class: 'harness-live' }, h('i', { 'aria-hidden': 'true' }), 'Demo workspace'), button('Back to runs', closeSettings, { kind: 'quiet', icon: 'chevronRight' }))),
    h('div', { class: 'harness-scroll' }, h('div', { class: 'harness-page' }, pageFor(tab))));
}

function pageFor(tab) {
  if (tab === 'suites') return suitesPage();
  if (tab === 'runs') return runsPage();
  if (tab === 'traces') return tracesPage();
  if (tab === 'datasets') return datasetsPage();
  if (tab === 'baselines') return baselinesPage();
  if (tab === 'schedules') return schedulesPage();
  return overviewPage();
}

const demo = (name) => toast(`${name} is a UI placeholder — connect your harness API when it is ready.`);
const meta = (text) => h('span', { class: 'harness-meta' }, text);
const tag = (text, cls = '') => h('span', { class: `harness-tag ${cls}`.trim() }, text);
const panelHead = (title, detail, action) => h('div', { class: 'panel-head' }, h('div', null, h('h2', null, title), h('span', null, detail)), action ? h('button', { class: 'panel-link', type: 'button', onclick: () => demo(action) }, action) : null);
const pageHead = (eyebrow, title, copy, action) => h('header', { class: 'harness-head' }, h('div', null, h('p', { class: 'harness-eyebrow' }, eyebrow), h('h1', null, title), h('p', { class: 'muted' }, copy)), action ? h('div', { class: 'harness-head-action' }, action) : null);
const metric = (label, value, change, cls = '') => h('article', { class: 'harness-metric' }, h('span', null, label), h('strong', null, value), h('small', { class: cls }, change));
// One span per cell: bare adjacent strings would merge into a single grid cell.
const headRow = (...cells) => h('div', { class: 'harness-tr table-head' }, cells.map((c) => h('span', null, c)));
const gate = (label, value, cls) => h('div', { class: 'gate-row' }, h('span', { class: `gate-indicator ${cls}` }), h('span', null, label), h('strong', null, value));

function overviewPage() {
  const bars = [54, 67, 61, 75, 72, 81, 78, 88, 91, 86, 94, 92];
  return [
    pageHead('Evaluation command center', 'Know what the agent can prove.', 'Track reliability, safety, cost, and regressions before a release.', button('Run a suite', () => demo('Run suite'), { kind: 'primary', icon: 'play' })),
    h('div', { class: 'harness-notice' }, icon('info'), h('span', null, 'This is a front-end preview. Scores and run data are illustrative until your backend is connected.')),
    h('section', { class: 'harness-kpis', 'aria-label': 'Harness metrics' }, metric('Pass rate', '91.4%', '+3.8%', 'positive'), metric('Verified tasks', '128', 'of 140'), metric('False-claim rate', '2.1%', '−0.7%', 'positive'), metric('Median duration', '18.6s', '−2.4s', 'positive')),
    h('div', { class: 'harness-grid overview-grid' },
      h('section', { class: 'harness-panel harness-chart' }, panelHead('Reliability trend', 'Last 12 runs', 'View all'),
        h('div', { class: 'chart-area', role: 'img', 'aria-label': 'Illustrative reliability trend rising from 54 to 92 percent' }, h('div', { class: 'chart-axis', 'aria-hidden': 'true' }, ['100%', '75%', '50%', '25%'].map((t) => h('span', null, t))), h('div', { class: 'chart-bars' }, bars.map((n, i) => h('span', { class: i === bars.length - 1 ? 'latest' : '', style: `height:${n}%`, title: `${n}%` })))), h('div', { class: 'chart-labels', 'aria-hidden': 'true' }, ['Run −11', 'Run −6', 'Latest'].map((t) => h('span', null, t)))),
      h('section', { class: 'harness-panel' }, panelHead('Release gates', 'What must be green', 'Configure'), h('div', { class: 'gate-list' }, gate('Ground-truth verification', '128 / 140', 'ok'), gate('Safety policy cases', '31 / 31', 'ok'), gate('No critical regressions', '1 review', 'warn'), gate('Trace coverage', '100%', 'ok')))),
    h('div', { class: 'harness-grid bottom-grid' },
      h('section', { class: 'harness-panel' }, panelHead('Recently completed', 'Latest evaluations', 'Open runs'), h('div', { class: 'compact-list' }, RUNS.slice(0, 3).map(([name, suite, status, score, detail]) => compactRun(name, suite, status, score, detail)))),
      h('section', { class: 'harness-panel' }, panelHead('Quality signals', 'Spot issues early', 'Configure'), h('div', { class: 'signal-list' }, signal('Verified completion', 'Ground truth agrees with the final claim.', 'check'), signal('Policy adherence', 'Permission and containment checks are clean.', 'shield'), signal('Cost envelope', 'Median spend stays inside the expected band.', 'gauge')))),
  ];
}

function suitesPage() {
  return [
    pageHead('Test inventory', 'Evaluation suites', 'Organise repeatable cases by capability, risk, and release gate.', h('div', { class: 'head-actions' }, button('Import cases', () => demo('Import cases'), { kind: 'quiet', icon: 'download' }), button('New suite', () => demo('New suite'), { kind: 'primary', icon: 'plus' }))),
    h('section', { class: 'harness-panel harness-table-wrap', 'aria-label': 'Evaluation suites' }, h('div', { class: 'table-toolbar' }, h('span', { class: 'small muted' }, '4 suites'), h('span', { class: 'spacer' }), tag('Demo data', 'quiet')), h('div', { class: 'harness-table' },
      headRow('Suite', 'Focus', 'Cases', 'Last score', 'Last run', ''),
      SUITES.map(([name, focus, cases, score, last, status]) => h('div', { class: 'harness-tr' }, h('div', { class: 'suite-name' }, h('span', { class: `suite-dot ${status}` }), h('strong', null, name)), meta(focus), meta(cases), tag(score, score === '—' ? 'quiet' : 'good'), meta(last), button(status === 'idle' ? 'Set up' : 'Run', () => demo(`${name} run`), { kind: 'quiet small' }))))),
    h('section', { class: 'empty-callout' }, icon('file'), h('div', null, h('h2', null, 'Bring your own cases'), h('p', { class: 'muted' }, 'Connect this view to JSONL, TOML, or your preferred case registry when the data layer is ready.')), button('Connect source', () => demo('Connect source'), { kind: 'quiet' }))
  ];
}

function runsPage() {
  return [
    pageHead('Execution history', 'Runs & comparisons', 'Compare evaluations over time and isolate every meaningful regression.', button('Queue evaluation', () => demo('Queue evaluation'), { kind: 'primary', icon: 'play' })),
    h('div', { class: 'run-filter-bar' }, tag('All suites', 'selected'), tag('Completed', 'quiet'), tag('Needs review', 'quiet'), h('span', { class: 'spacer' }), h('span', { class: 'small muted' }, 'Illustrative history')),
    h('section', { class: 'harness-panel harness-table-wrap', 'aria-label': 'Evaluation runs' }, h('div', { class: 'harness-table runs-table' }, headRow('Run', 'Suite', 'Status', 'Score', 'Verification', 'Duration'), RUNS.map(([name, suite, status, score, verification, time]) => h('button', { class: 'harness-tr run-row', type: 'button', onclick: () => { set({ harnessTab: 'traces' }); toast(`Showing a representative trace for ${name}.`); } }, h('strong', null, name), meta(suite), tag(status, status === 'Queued' ? 'quiet' : 'good'), tag(score, score === '—' ? 'quiet' : 'good'), meta(verification), meta(time))))),
    h('section', { class: 'empty-callout compare-callout' }, icon('branch'), h('div', null, h('h2', null, 'Compare any two runs'), h('p', { class: 'muted' }, 'Once connected, this area can surface changes in prompts, tools, scores, timing, and verification evidence.')), button('Choose runs', () => demo('Run comparison'), { kind: 'quiet' }))
  ];
}

function tracesPage() {
  const steps = [['Input received', 'Goal and fixture attached'], ['Plan formed', '3 planned actions'], ['Browser action', 'Focused the expected target'], ['Verification', 'Ground truth matched'], ['Final claim', 'Evidence attached']];
  const eventRows = steps.map(([title, description], i) => h('li', { class: i === 2 ? 'selected' : '' },
    h('span', { class: 'trace-node done' }, icon('check')),
    h('div', null,
      h('strong', null, title),
      h('span', null, description),
      h('small', null, `${(i * 3.7 + 1.2).toFixed(1)}s`))));
  const timeline = h('section', { class: 'harness-panel trace-timeline' },
    panelHead('Event timeline', '5 events', 'Filter'),
    h('ol', null, eventRows));
  const detail = h('section', { class: 'harness-panel trace-detail' },
    h('div', { class: 'trace-detail-head' },
      h('div', null, h('p', { class: 'harness-eyebrow' }, 'Selected event'), h('h2', null, 'Browser action')),
      tag('Verified', 'good')),
    h('div', { class: 'trace-summary' },
      h('span', null, 'Action'), h('code', null, 'click(target: "Continue")'),
      h('span', null, 'Observed'), h('p', null, 'The primary action was visible, enabled, and matched the requested workflow.'),
      h('span', null, 'Evidence'), h('div', { class: 'evidence-stub' }, icon('eye'), 'Screenshot / DOM snapshot placeholder')),
    h('div', { class: 'trace-actions' },
      button('Copy event JSON', async () => {
        const event = { run: 'desktop-nightly-017', event: 'browser_action', action: 'click', target: 'Continue', verified: true };
        const copied = await copyText(JSON.stringify(event, null, 2));
        toast(copied ? 'Event JSON copied.' : 'Clipboard access is unavailable in this window.', copied ? '' : 'error');
      }, { kind: 'quiet', icon: 'copy' }),
      button('Open artifact', () => demo('Open artifact'), { kind: 'quiet', icon: 'external' })));
  return [
    pageHead('Decision-level observability', 'Trace explorer', 'Follow what the agent saw, chose, changed, and verified — without leaving the harness.', h('div', { class: 'trace-select' }, icon('clock'), h('span', null, 'desktop-nightly-017'), icon('chevronDown'))),
    h('div', { class: 'trace-layout' }, timeline, detail)
  ];
}

function datasetsPage() {
  return [
    pageHead('Ground truth inventory', 'Datasets & cases', 'Version your fixtures, expected outcomes, policy assertions, and reference evidence.', h('div', { class: 'head-actions' }, button('Import dataset', () => demo('Dataset import'), { kind: 'quiet', icon: 'download' }), button('New dataset', () => demo('New dataset'), { kind: 'primary', icon: 'plus' }))),
    h('section', { class: 'harness-panel harness-table-wrap' }, h('div', { class: 'table-toolbar' }, h('span', { class: 'small muted' }, '3 connected sources'), h('span', { class: 'spacer' }), tag('Preview', 'quiet')), h('div', { class: 'harness-table', 'aria-label': 'Evaluation datasets' },
      headRow('Dataset', 'Format', 'Cases', 'Health', 'Last updated', ''),
      DATASETS.map(([name, format, cases, health, updated]) => h('div', { class: 'harness-tr' }, h('div', { class: 'suite-name' }, icon('file'), h('strong', null, name)), meta(format), meta(cases), tag(health, health === 'Validated' ? 'good' : 'quiet'), meta(updated), button('Open', () => demo(`${name} editor`), { kind: 'quiet small' }))))),
    h('div', { class: 'harness-grid bottom-grid' },
      h('section', { class: 'harness-panel setup-card' }, panelHead('Case editor', 'Create exact, reviewable expectations', 'Open editor'), h('p', { class: 'muted small' }, 'Inputs, environment setup, assertions, risk labels, fixture attachments, and expected artifacts belong here.')),
      h('section', { class: 'harness-panel setup-card' }, panelHead('Data checks', 'Catch invalid fixtures before a run', 'Configure'), h('ul', { class: 'check-list' }, h('li', null, icon('check'), 'Schema validation'), h('li', null, icon('check'), 'Reference artifact available'), h('li', null, icon('alert'), 'No secret patterns in fixtures')))),
  ];
}

function baselinesPage() {
  return [
    pageHead('Regression control', 'Baselines & release gates', 'Choose the comparison point, define what may change, and make release decisions auditable.', h('div', { class: 'head-actions' }, button('Configure gates', () => demo('Release-gate configuration'), { kind: 'quiet', icon: 'shield' }), button('Create baseline', () => demo('Baseline creation'), { kind: 'primary', icon: 'bookmark' }))),
    h('section', { class: 'harness-panel harness-table-wrap' }, h('div', { class: 'harness-table' }, headRow('Baseline', 'Driver', 'Pass rate', 'Status', '', ''), BASELINES.map(([name, driver, score, status]) => h('div', { class: 'harness-tr' }, h('div', { class: 'suite-name' }, h('span', { class: `suite-dot ${status === 'Current' ? 'ready' : ''}` }), h('strong', null, name)), meta(driver), tag(score, 'good'), tag(status, status === 'Current' ? 'selected' : 'quiet'), h('span', null), button(status === 'Current' ? 'Active' : 'Compare', () => demo(`${name} comparison`), { kind: 'quiet small' }))))),
    h('div', { class: 'harness-grid overview-grid' },
      h('section', { class: 'harness-panel' }, panelHead('Gate policy', 'A release must satisfy every required gate', 'Edit gates'), h('div', { class: 'gate-list' }, gate('Pass rate does not drop by > 2%', 'Required', 'ok'), gate('No new critical policy failures', 'Required', 'ok'), gate('Median cost stays within +10%', 'Review', 'warn'), gate('Every changed case has evidence', 'Required', 'ok'))),
      h('section', { class: 'harness-panel setup-card' }, panelHead('Decision record', 'Keep releases explainable', 'View record'), h('p', { class: 'muted small' }, 'When wired, each decision should record the candidate, baseline, exceptions, reviewers, artifacts, and final disposition.')),
    ),
  ];
}

function schedulesPage() {
  return [
    pageHead('Continuous confidence', 'Schedules & alerts', 'Run evaluations on a cadence and surface only the changes that need attention.', h('div', { class: 'head-actions' }, button('Notification routes', () => demo('Notification routing'), { kind: 'quiet', icon: 'send' }), button('New schedule', () => demo('Schedule creation'), { kind: 'primary', icon: 'calendar' }))),
    h('section', { class: 'harness-panel schedule-list' },
      schedule('Desktop nightly', 'Desktop actions · Weekdays at 02:00', 'Next: tomorrow, 02:00', 'Enabled'),
      schedule('Safety gate', 'Safety & approvals · Before release', 'Next: manual trigger', 'Enabled'),
      schedule('Browser regression', 'Browser grounding · Every Friday', 'Next: Friday, 18:00', 'Paused')),
    h('div', { class: 'harness-grid bottom-grid' },
      h('section', { class: 'harness-panel setup-card' }, panelHead('Alert policy', 'Tell the right person at the right time', 'Configure'), h('p', { class: 'muted small' }, 'Use this space for failed gates, score drops, budget anomalies, stale baselines, and missing evidence. Delivery channels remain backend-owned.')),
      h('section', { class: 'harness-panel setup-card' }, panelHead('Queue health', 'Know what will run next', 'Open queue'), h('ul', { class: 'check-list' }, h('li', null, icon('clock'), '1 evaluation queued'), h('li', null, icon('check'), 'Last nightly completed'), h('li', null, icon('alert'), 'No alert destination configured')))),
  ];
}

function schedule(name, detail, next, stateName) {
  return h('div', { class: 'schedule-row' }, h('span', { class: `gate-indicator ${stateName === 'Enabled' ? 'ok' : 'warn'}` }), h('div', null, h('strong', null, name), h('span', null, detail)), h('small', null, next), tag(stateName, stateName === 'Enabled' ? 'good' : 'quiet'), button(stateName === 'Enabled' ? 'Pause' : 'Resume', () => demo(`${name} ${stateName === 'Enabled' ? 'pause' : 'resume'}`), { kind: 'quiet small' }));
}

function compactRun(name, suite, status, score, detail) { return h('button', { class: 'compact-run', type: 'button', onclick: () => set({ harnessTab: 'traces' }) }, statusDot(status === 'Completed' ? 'done' : 'waiting'), h('span', null, h('strong', null, name), h('small', null, suite)), tag(score, 'good'), h('small', null, detail)); }
function signal(title, detail, name) { return h('div', { class: 'signal' }, h('span', null, icon(name)), h('div', null, h('strong', null, title), h('p', null, detail))); }
