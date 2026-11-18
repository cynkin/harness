// The New task screen (docs/designs/app-v3.md): its own place, not the bottom of a run. A large
// field, the settings for this task beside it, one primary action. Continuing a task is the dock
// under that task (views/task.js), never here.
import { BROWSERS } from './settings.js';
import { h, clear, button, statusDot } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, MODES } from '../store.js';
import { startTask, openTask } from '../app.js';
import { select, pickFolder } from './sheets.js';
import { previewOf } from './run.js';

const TOOLSETS = { core: 'Core', browser: 'Browser', app: 'Apps', shell: 'Shell', files: 'Files', web: 'Web', system: 'System', agents: 'Sub-agents', memory: 'Memory' };
const IDEAS = [
  ['globe', 'Research something', 'Research a topic on the web and write the key findings to a file in my working folder.'],
  ['file', 'Organise files', 'Look through my working folder, organise the files into sensible groups, and write an index of what you changed.'],
  ['app', 'Work in an app', 'Open the relevant desktop app and help me complete this task: '],
];

// The unsent goal is kept on this device; storage may be off, so neither call may throw.
function readDraft() { try { return localStorage.getItem('cuse.task-draft') || ''; } catch { return ''; } }
function writeDraft(text) {
  try { text ? localStorage.setItem('cuse.task-draft', text) : localStorage.removeItem('cuse.task-draft'); } catch { /* storage is off */ }
}

let el = null;

/** Draws the screen into `root`; `goal` (from Run again or an idea) replaces the draft. */
export function renderHome(root, goal = null) {
  const cfg = state.info?.config || {};
  const models = [...new Set(Object.values(cfg.models || {}).flat())];
  const goalEl = h('textarea', { class: 'nt-goal', id: 'composer', rows: 6, 'aria-label': 'New task: what should the PC do?', placeholder: 'Describe the outcome you want. For example: find the cheapest flight from Leeds to Lisbon next Friday and write the options to flights.txt' });
  goalEl.value = goal ?? readDraft();
  const mode = select('Mode', MODES, cfg.mode || 'ask');
  const modeHint = h('span', { class: 'nt-hint' });
  const syncMode = () => { modeHint.textContent = (MODES.find(([k]) => k === mode.value) || [])[2] || ''; };
  mode.addEventListener('change', syncMode); syncMode();
  const effort = select('Effort', [['', 'Default', 'What Settings says for this model'], ['off', 'Off', 'No extra thinking. Fastest and cheapest'], ['low', 'Low', 'A little thought before each step'], ['medium', 'Medium', 'Balanced. Slower, more reasoning tokens'], ['high', 'High', 'Thinks hardest. Slowest, costs the most']], '');
  const model = select('Model', [['', `Default${cfg.models?.driver?.[0] ? ` (${cfg.models.driver[0]})` : ''}`], ...models.map((m) => [m, m])], '');
  const browserUse = cfg.browser?.use || 'own';
  const browser = select('Browser', BROWSERS, browserUse);
  const folder = h('input', { class: 'input mono', type: 'text', value: state.info?.workdir || '', 'aria-label': 'Working folder', spellcheck: 'false' });
  const on = new Set(cfg.toolsets || Object.keys(TOOLSETS));
  const chips = h('div', { class: 'chips', role: 'group', 'aria-label': 'Tool sets' }, Object.entries(TOOLSETS).map(([k, label]) =>
    h('label', { class: 'chip' }, h('input', { type: 'checkbox', checked: on.has(k), value: k, disabled: k === 'core' }), h('span', null, label))));
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const start = button('Start task', () => go(), { kind: 'primary big', icon: 'play', 'aria-keyshortcuts': 'Control+Enter' });
  const go = async () => {
    const text = goalEl.value.trim();
    if (!text) { err.textContent = 'Write what the PC should do first.'; err.hidden = false; goalEl.focus(); return; }
    start.disabled = true; err.hidden = true;
    try {
      await startTask({
        goal: text, mode: mode.value, workdir: folder.value.trim() || undefined, driver: model.value || undefined,
        effort: effort.value || undefined,
        browser: browser.value, toolsets: [...chips.querySelectorAll('input:checked')].map((x) => x.value),
      });
      writeDraft(null);
    } catch (e) { err.textContent = e.message; err.hidden = false; start.disabled = false; }
  };
  goalEl.addEventListener('input', () => writeDraft(goalEl.value));
  goalEl.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); go(); }
    else if (ev.key === 'Escape' && !ev.isComposing) { ev.preventDefault(); goalEl.blur(); }
  });
  const setting = (label, control, hint) => h('label', { class: 'nt-setting' }, h('span', { class: 'nt-label' }, label), control, hint || null);
  const more = h('details', { class: 'nt-more' },
    h('summary', null, icon('chevronRight'), h('span', null, 'Model, browser and tools')),
    h('div', { class: 'nt-more-body' },
      h('div', { class: 'nt-row' }, setting('Model', model), setting('Browser', browser)),
      h('p', { class: 'nt-hint' }, browserUse === 'everyday'
        ? 'Your current browser is selected. It is experimental: use a separate browser for safer task isolation.'
        : 'A separate visible browser keeps the task easy to supervise; hidden mode is best for unattended evaluation.'),
      h('div', { class: 'nt-setting' }, h('span', { class: 'nt-label' }, 'Tool sets'), chips)));
  const waiting = state.sessions.filter((s) => s.status === 'waiting' || s.status === 'running').slice(0, 4);
  el = { goal: goalEl };
  clear(root, h('div', { class: 'nt' },
    h('header', { class: 'nt-head' },
      h('h1', { class: 'nt-title' }, 'New task'),
      h('p', { class: 'nt-sub' }, 'Say what you want done on this PC. You stay in control: anything risky waits for your yes.')),
    h('div', { class: 'nt-sheet' },
      goalEl,
      h('div', { class: 'nt-settings', role: 'group', 'aria-label': 'Settings for this task' },
        setting('Mode', mode), setting('Effort', effort),
        h('div', { class: 'nt-setting nt-folder' }, h('span', { class: 'nt-label' }, 'Working folder'),
          h('span', { class: 'field-inline' }, folder, button('Browse', (ev) => pickFolder(folder, ev.currentTarget), { kind: 'quiet small', icon: 'folder' })))),
      h('div', { class: 'nt-modeline' }, icon('shield'), modeHint),
      more,
      err,
      h('div', { class: 'nt-go' }, h('span', { class: 'nt-keys' }, h('kbd', null, 'Ctrl'), h('kbd', null, 'Enter')), start)),
    h('section', { class: 'nt-ideas', 'aria-label': 'Ideas' },
      h('h2', { class: 'nt-h2' }, 'Ideas to start from'),
      h('div', { class: 'nt-idea-row' }, IDEAS.map(([ic, title, text]) => h('button', { class: 'nt-idea', type: 'button', onclick: () => { goalEl.value = text; writeDraft(text); goalEl.focus(); goalEl.setSelectionRange(text.length, text.length); } },
        icon(ic), h('span', null, title))))),
    waiting.length ? h('section', { class: 'nt-ongoing', 'aria-label': 'Going on now' },
      h('h2', { class: 'nt-h2' }, 'Going on now'),
      waiting.map((s) => h('button', { class: `nt-task${s.status === 'waiting' ? ' need' : ''}`, type: 'button', onclick: () => openTask(s.id, { focus: true }) },
        statusDot(s.status), h('span', { class: 'nt-task-text' }, h('span', { class: 'ell nt-task-goal' }, s.goal), h('span', { class: 'ell nt-task-sub' }, previewOf(s)))))) : null));
  root.scrollTop = 0;
  requestAnimationFrame(() => { if (!document.querySelector('.scrim')) goalEl.focus(); });
}

export const focusNewTask = () => el?.goal?.focus();
