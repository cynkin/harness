// The New task screen (docs/designs/app-v3.md): its own place, not the bottom of a run. A large
// field, the settings for this task beside it, one primary action. Continuing a task is the dock
// under that task (views/task.js), never here.
import { BROWSERS } from './settings.js';
import { h, clear, button, shortModel } from '../dom.js';
import { get, post } from '../api.js';
import { afterDialog, armKey } from '../ui/gesture.js';
import { slashMenu, attachments } from '../ui/compose.js';
import { icon } from '../icons.js';
import { state, MODES, MODE_CHIP, promptGlyph } from '../store.js';
import { startTask, toast, openNewTask } from '../app.js';
import { select, pickFolder } from './sheets.js';
import { loadWorkspaces } from './nav.js';
import { createSelect } from '../ui/select.js';
import { pixelGrid } from '../ui/grid.js';
import { hero } from './hero.js';
import { openScheduled } from './scheduled.js';

const select_ = (...a) => select(...a);

const TOOLSETS = { core: 'Core', browser: 'Browser', app: 'Apps', shell: 'Shell', files: 'Files', web: 'Web', system: 'System', agents: 'Sub-agents', memory: 'Memory', artifacts: 'Pages' };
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
  const goalEl = h('textarea', { class: 'ec-input', id: 'composer', rows: 1, 'aria-label': 'New task: what should the PC do?', placeholder: 'Describe the outcome you want' });
  goalEl.value = goal ?? readDraft();
  // The mode as a short chip ("ask first"); the list says each in full.
  const mode = createSelect('Mode', MODES.map(([k, label, hint]) => [k, MODE_CHIP[k] || label, `${label}. ${hint || ''}`.trim()]), cfg.mode || 'ask', { cls: 'ec-chip bordered' });
  const modeHint = h('span', { class: 'nt-hint' });
  const syncMode = () => { modeHint.textContent = (MODES.find(([k]) => k === mode.value) || [])[2] || ''; };
  mode.addEventListener('change', syncMode); syncMode();
  const effort = select('Effort', [['', 'Default', 'What Settings says for this model'], ['off', 'Off', 'No extra thinking. Fastest and cheapest'], ['low', 'Low', 'A little thought before each step'], ['medium', 'Medium', 'Balanced. Slower, more reasoning tokens'], ['high', 'High', 'Thinks hardest. Slowest, costs the most']], '');
  // Flash is the default; a Pro (or any stronger) model is chosen only on purpose here.
  const driver0 = cfg.models?.driver?.[0] || '';
  const flash = /flash/i.test(driver0) ? '' : (models.find((m) => /flash/i.test(m)) || '');
  // The model as a short chip ("flash", never "deepseek:deepseek-flash"); the list has the full ids.
  const model = createSelect('Model', [['', short(driver0) || 'Default', `Default${driver0 ? `: ${driver0}` : ''}`], ...models.map((m) => [m, short(m), `${m}${/pro\b|-pro|opus/i.test(m) ? '. Stronger and slower; costs more. Pick it on purpose.' : /flash/i.test(m) ? '. Fast and cheap: the default' : ''}`])], flash, { cls: 'ec-chip' });
  const browserUse = cfg.browser?.use || 'own';
  const browser = select('Browser', BROWSERS, browserUse);
  // Tick A (docs/designs/bridge.md 4): this task only, off for every new task, never remembered.
  const locks = state.info?.locks || {};
  const signIns = h('input', { type: 'checkbox' });
  const signInsWhy = h('span', { class: 'nt-hint' });
  const syncSignIns = () => {
    const hidden = browser.value === 'headless', org = locks.security_auto === false;
    signIns.disabled = hidden || org;
    if (signIns.disabled) signIns.checked = false;
    signInsWhy.textContent = org ? 'Set by your organization: sign-ins are not handled by the agent.' : hidden ? 'Only in a browser you can see: pick a visible browser first.' : 'Uses your saved sign-ins (Settings › Sign-ins) in this task only.';
  };
  browser.addEventListener('change', syncSignIns); syncSignIns();
  // Tick B (bridge.md 4): administrator commands in this task only; off for every new task.
  const admin = h('input', { type: 'checkbox', disabled: locks.admin_helper === false });
  const adminWhy = h('span', { class: 'nt-hint' }, locks.admin_helper === false
    ? 'Set by your organization: administrator commands are not allowed.'
    : 'Windows shows its own prompt once; you click Yes yourself. Commands still pass the safety checks.');
  // Tick D (docs/designs/captcha.md): solve CAPTCHAs and bot checks in this task only; off for every new task.
  const botsAlways = Number(cfg.limits?.bot_checks || 0) !== 0, botsOrg = locks.bot_checks === false;
  const bots = h('input', { type: 'checkbox', checked: botsAlways && !botsOrg, disabled: botsAlways || botsOrg });
  const botsWhy = h('span', { class: 'nt-hint' }, botsOrg ? 'Set by your organization: bot checks are not solved by the agent.'
    : botsAlways ? 'On for every task (Settings › Workspace › Bot checks).'
    : 'Sites use these to keep automation out: solving one may break their terms or get you blocked.');
  // Plan mode (claude-code-adoption.md, 5): this task only; off for every new task.
  const planFirst = h('input', { type: 'checkbox' });
  // Profile (W18): a named set of settings for this task; the choices below override it.
  let profile = { value: '' };
  const profileSlot = h('span', null, select('Profile', [['', 'None']], ''));
  get('/api/profiles').then((list) => {
    if (!list?.length) return;
    profile = select('Profile', [['', 'None', 'The settings as they are'], ...list.map((p) => [p.name, p.name, p.description || p.level])], '');
    clear(profileSlot, profile);
  }).catch(() => {});
  const folder = h('input', { class: 'input mono', type: 'text', value: state.info?.workdir || '', 'aria-label': 'Working folder', spellcheck: 'false' });
  const denied = new Set(locks.toolsets_denied || []);
  const on = new Set((cfg.toolsets || Object.keys(TOOLSETS)).filter((k) => !denied.has(k)));
  const chips = h('div', { class: 'chips', role: 'group', 'aria-label': 'Tool sets' }, Object.entries(TOOLSETS).map(([k, label]) =>
    h('label', { class: 'chip' }, h('input', { type: 'checkbox', checked: on.has(k), value: k, disabled: k === 'core' || denied.has(k) }), h('span', { title: denied.has(k) ? 'Set by your organization' : null }, label))));
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const start = h('button', { class: 'ec-send', type: 'button', onclick: () => go(), 'aria-label': 'Start task', 'aria-keyshortcuts': 'Enter', title: 'Start task (Enter)' }, icon('arrowUp'));
  // "/" lists the custom commands (the server expands "/name args"); files and images attach
  // with the paperclip, by dropping on the card or by pasting, into the chosen working folder.
  const menu = slashMenu(goalEl);
  // The workspace (a named folder) every task starts in: pick one, or add one. Adding a folder
  // that is already a workspace selects that one. The last one used is remembered here.
  const NEW = '__new__';
  let wsPick = { value: '' };
  const wsSlot = h('span', { class: 'ws-slot' });
  // Add workspace: Windows' folder picker opens; the folder's name is the workspace's name.
  const wsForm = h('div', { hidden: true });
  const lastWs = () => { try { return localStorage.getItem('cuse.workspace') || ''; } catch { return ''; } };
  let shownWs = '';
  let afterWs = () => {};          // the folder line under the composer follows the picker
  function drawWorkspaces(select = lastWs()) {
    const list = state.workspaces || [];
    const options = [...list.map((w) => [w.folder, w.name, w.folder]), [NEW, 'Add workspace…', 'Pick a folder']];
    const pick = list.some((w) => w.folder === select) ? select : (list[0]?.folder || NEW);
    wsPick = select_('Workspace', options, pick);
    shownWs = pick;
    wsPick.addEventListener('change', () => { if (wsPick.value === NEW) addWorkspace(); else shownWs = wsPick.value; });
    clear(wsSlot, wsPick);
    wsPick.addEventListener('change', () => afterWs());
    afterWs();
  }
  async function addWorkspace() {
    const back = shownWs;
    let path = '';
    try { ({ path } = await afterDialog(post('/api/pick-folder', { start: '' }))); } catch (e) { toast(e.message, 'error'); }
    if (!path) { drawWorkspaces(back); return; }
    const name = path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || path;
    try {
      const w = await post('/api/workspaces', { name, folder: path });
      await loadWorkspaces();
      drawWorkspaces(w.folder);
      try { localStorage.setItem('cuse.workspace', w.folder); } catch { /* only for now */ }
      toast(w.new ? `Workspace “${w.name}” added.` : `That folder is already the workspace “${w.name}”: selected it.`);
    } catch (e) { toast(e.message, 'error'); drawWorkspaces(back); }
  }  const chosenFolder = () => (wsPick.value && wsPick.value !== NEW ? wsPick.value : '');
  drawWorkspaces(lastWs());
  loadWorkspaces().then(() => drawWorkspaces(wsPick.value && wsPick.value !== NEW ? wsPick.value : lastWs()));
  const att = attachments({ workdir: () => chosenFolder(), onError: (t) => { err.textContent = t; err.hidden = false; } });
  const go = async () => {
    const text = goalEl.value.trim();
    if (!text) { err.textContent = 'Write what the PC should do first.'; err.hidden = false; goalEl.focus(); return; }
    if (att.busy()) { err.textContent = 'Wait a moment: an attachment is still being saved.'; err.hidden = false; return; }
    if (!chosenFolder()) { err.textContent = 'Pick a workspace, or add one with a name and a folder.'; err.hidden = false; return; }
    start.disabled = true; err.hidden = true;
    try { localStorage.setItem('cuse.workspace', chosenFolder()); } catch { /* remembered only when it can be */ }
    glideFrom = box.getBoundingClientRect();
    try {
      await startTask({
        goal: text + att.suffix(), mode: mode.value, workdir: chosenFolder(), driver: model.value || undefined,
        effort: effort.value || undefined,
        browser: browser.value, sign_ins: signIns.checked && !signIns.disabled ? true : undefined,
        admin: admin.checked && !admin.disabled ? true : undefined,
        bot_checks: bots.checked && !botsOrg ? true : undefined, plan: planFirst.checked ? true : undefined, profile: profile.value || undefined, toolsets: [...chips.querySelectorAll('input:checked')].map((x) => x.value),
      });
      writeDraft(null); att.clear();
    } catch (e) { glideFrom = null; err.textContent = e.message; err.hidden = false; start.disabled = false; }
  };
  // The field grows with what is written (up to about eight lines), then scrolls.
  const grow = () => { goalEl.style.height = 'auto'; goalEl.style.height = `${Math.min(goalEl.scrollHeight, 200)}px`; };
  goalEl.addEventListener('input', () => { writeDraft(goalEl.value); grow(); });
  // Enter sends, Shift+Enter is a new line (app-v4.md, section 4). The "/" menu takes Enter first.
  goalEl.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); armKey(ev, goalEl); go(); }
    else if (ev.key === 'Escape' && !ev.isComposing) { ev.preventDefault(); goalEl.blur(); }
  });
  goalEl.addEventListener('focus', () => box.classList.add('focused'));
  goalEl.addEventListener('blur', () => box.classList.remove('focused'));
  const setting = (label, control, hint) => h('label', { class: 'nt-setting' }, h('span', { class: 'nt-label' }, label), control, hint || null);
  const more = h('details', { class: 'nt-more' },
    h('summary', null, icon('chevronRight'), h('span', null, 'Model, browser and tools')),
    h('div', { class: 'nt-more-body' },
      h('div', { class: 'nt-row' }, setting('Browser', browser), setting('Profile', profileSlot)),
      h('label', { class: 'check nt-signins' }, signIns, h('span', null, 'Handle sign-ins and codes in this task'), signInsWhy),
      h('label', { class: 'check nt-signins' }, admin, h('span', null, 'Allow administrator commands in this task'), adminWhy),
      state.info?.editions?.bot_checks === false ? null  // public edition (public-export.md)
        : h('label', { class: 'check nt-signins' }, bots, h('span', null, 'Solve CAPTCHAs and bot checks in this task'), botsWhy),
      h('label', { class: 'check nt-signins' }, planFirst, h('span', null, 'Plan first, then wait for my approval'),
        h('span', { class: 'nt-hint' }, 'The agent only reads and writes a plan; nothing is changed until you approve it.')),
      browserUse === 'everyday' ? h('p', { class: 'nt-hint warn' }, icon('alert'), 'Your current browser is selected. It is experimental: use a separate browser for safer task isolation.') : null,
      h('div', { class: 'nt-setting' }, h('span', { class: 'nt-label' }, 'Tool sets'), chips)));
  el = { goal: goalEl };
  // The empty conversation (app-v4.md, section 2; reference.html "empty"): one question, the
  // composer centred in the page, and under it the workspace and its folder. The rest of the
  // task's settings fold under "More options".
  const folderLine = h('span', { class: 'ec-path mono' });
  const syncFolder = () => { folderLine.textContent = chosenFolder(); };
  afterWs = syncFolder;
  const moreBtn = h('button', { class: 'ec-more', type: 'button', 'aria-expanded': 'false', onclick: () => { more.open = !more.open; moreBtn.setAttribute('aria-expanded', String(more.open)); } }, 'More options');
  more.classList.add('ec-details');
  more.addEventListener('toggle', () => moreBtn.setAttribute('aria-expanded', String(more.open)));
  const box = h('div', { class: 'ec-composer' },
    att.chips,
    h('div', { class: 'ec-row' },
      h('span', { class: 'ec-glyph pglyph', 'aria-hidden': 'true', hidden: !promptGlyph() }, promptGlyph()),
      h('div', { class: 'ec-field' }, menu.root, goalEl),
      mode, model, start));
  // The site's grid behind this screen only, and the type-to-pixel run above the question
  // (docs/designs/app-site-design.md, section 3).
  const ec = h('div', { class: 'ec' });
  ec.append(pixelGrid(ec), h('div', { class: 'ec-inner' },
    h('div', { class: 'ec-hero' }, hero()),
    h('p', { class: 'ec-q' }, 'What should happen?'),
    box,
    h('div', { class: 'ec-under' },
      h('span', { class: 'ec-ws' }, h('span', null, 'In'), wsSlot), folderLine,
      h('span', { class: 'ec-attach' }, att.button, att.input), moreBtn,
      // Schedule: the same words as a repeating job (docs/designs/scheduled-app.md).
      button('Schedule', () => openScheduled('new', { goal: goalEl.value.trim(), mode: mode.value, workdir: chosenFolder() }),
        { kind: 'quiet ec-schedule', icon: 'clock', title: 'Run this on a schedule instead' })),
    wsForm,
    err,
    more));
  clear(root, ec);
  att.wire(box);
  syncFolder();
  // The workspace picker is redrawn when the list arrives; the folder line follows it.
  root.scrollTop = 0;
  requestAnimationFrame(() => { grow(); if (!document.querySelector('.scrim, .cap-layer.open')) goalEl.focus(); });
}

// Where the composer was when the task was sent: views/task.js glides the run's composer from there.
let glideFrom = null;
export function takeGlide() { const r = glideFrom; glideFrom = null; return r; }
const short = shortModel;

// The sidebar's New workspace: Windows' folder picker at once; the folder's name names the
// workspace, which is then selected on the New task screen.
export async function openNewWorkspace() {
  let path = '';
  try { ({ path } = await afterDialog(post('/api/pick-folder', { start: '' }))); } catch (e) { toast(e.message, 'error'); return; }
  if (!path) return;
  const name = path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || path;
  try {
    const w = await post('/api/workspaces', { name, folder: path });
    await loadWorkspaces();
    try { localStorage.setItem('cuse.workspace', w.folder); } catch { /* only for now */ }
    toast(w.new ? `Workspace “${w.name}” added.` : `That folder is already the workspace “${w.name}”.`);
    openNewTask();
  } catch (e) { toast(e.message, 'error'); }
}
export const focusNewTask = () => el?.goal?.focus();
