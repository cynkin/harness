// The New task screen (internal notes): its own place, not the bottom of a run. A large
// field, the settings for this task beside it, one primary action. Continuing a task is the dock
// under that task (views/task.js), never here. What stays the same from task to task (browser,
// tool sets, MCP servers, hooks) is the chosen profile (docs/designs/profiles-app.md); what may
// change with each prompt is on the composer and under Task options.
import { h, clear, button, shortModel } from '../dom.js';
import { get, post } from '../api.js';
import { afterDialog, armKey } from '../ui/gesture.js';
import { slashMenu, attachments, microphone, insertAt } from '../ui/compose.js';
import { icon } from '../icons.js';
import { pcKey } from '../ui/keys.js';
import { state, MODES, MODE_CHIP, promptGlyph } from '../store.js';
import { startTask, toast, openNewTask, openSettings } from '../app.js';
import { select, pickFolder } from './sheets.js';
import { loadWorkspaces } from './nav.js';
import { createSelect } from '../ui/select.js';
import { createModelPick } from '../ui/modelpick.js';
import { pixelGrid } from '../ui/grid.js';
import { hero } from './hero.js';
import { segmented } from '../ui/segmented.js';
import { noPrice, keyTrouble } from '../ui/left.js';

const select_ = (...a) => select(...a);

const IDEAS = [
  ['globe', 'Research something', 'Research a topic on the web and write the key findings to a file in my working folder.'],
  ['file', 'Organise files', 'Look through my working folder, organise the files into sensible groups, and write an index of what you changed.'],
  ['app', 'Work in an app', 'Open the relevant desktop app and help me complete this task: '],
];

// The unsent goal is kept on this device; storage may be off, so neither call may throw.
function readDraft() { try { return localStorage.getItem('cuse.task-draft') || ''; } catch { return ''; } }
const lastProfile = () => { try { return localStorage.getItem('cuse.profile') || 'default'; } catch { return 'default'; } };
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
  const EFFORTS = [['', 'Default', 'What Settings says for this model'], ['off', 'Off', 'No extra thinking. Fastest and cheapest'], ['low', 'Low', 'A little thought before each step'], ['medium', 'Medium', 'Balanced. Slower, more reasoning tokens'], ['high', 'High', 'Thinks hardest. Slowest, costs the most']];
  // Flash is the default; a Pro (or any stronger) model is chosen only on purpose here.
  const driver0 = cfg.models?.driver?.[0] || '';
  const flash = /flash/i.test(driver0) ? '' : (models.find((m) => /flash/i.test(m)) || '');
  // The model as a short chip ("flash", never "deepseek:deepseek-flash"); the list has the full ids.
  // The model and its effort share one chip ("flash · medium"); its list has both, models first.
  const model = createModelPick([['', short(driver0) || 'Default', `Default${driver0 ? `: ${driver0}` : ''}`], ...models.map((m) => [m, short(m), `${m}${/pro\b|-pro|opus/i.test(m) ? '. Stronger and slower; costs more. Pick it on purpose.' : /flash/i.test(m) ? '. Fast and cheap: the default' : ''}`])], flash, EFFORTS, '');
  // A cost limit that cannot count this model: said before the task starts, not after the money is gone.
  const priceNote = h('p', { class: 'nt-hint ec-note', role: 'status', hidden: true });
  const syncPrice = () => {
    const words = noPrice(cfg, model.model ? [model.model] : cfg.models?.driver);
    priceNote.hidden = !words;
    clear(priceNote, words, ' ', button('Set a price', () => openSettings('models'), { kind: 'link' }));
  };
  model.addEventListener('change', syncPrice); syncPrice();
  // The profile (profiles-app.md): browser, tool sets, MCP servers and hooks for every task it
  // starts. The last one used is remembered on this device; "Edit profiles…" opens Settings.
  const EDIT = '__edit__';
  let profiles = [{ name: 'default', description: 'The settings as they are', browser: '', file: false }];
  let profile = { value: lastProfile() };
  const profileSlot = h('span', { class: 'ec-ws ec-profile' });
  // `default` with no file is the settings as they are: nothing is sent (no profile to apply).
  const sentProfile = () => {
    const p = profiles.find((x) => x.name === profile.value);
    return !p || (p.name === 'default' && p.file === false) ? undefined : p.name;
  };
  // Headless or not (docs/designs/island.md, 4): this task only; "settings" sends nothing.
  let where = 'settings';
  const WHERE = {
    settings: 'As your settings and profile say.',
    headless: 'A hidden browser, apps in the background. Never your mouse or keyboard.',
    screen: `Visible windows, with your real mouse and keyboard. ${pcKey()} takes them back at any time.`,
  };
  const browserSet = () => (profiles.find((p) => p.name === profile.value)?.browser || cfg.browser?.use || 'own');
  const browserOf = () => (where === 'headless' ? 'headless' : where === 'screen' && browserSet() === 'headless' ? 'own' : browserSet());
  function drawProfiles(pick = profile.value) {
    const options = [...profiles.map((p) => [p.name, p.name, p.description || (p.level === 'home' ? '' : `From the ${p.level}`)]),
      [EDIT, 'Edit profiles…', 'Add, change or remove profiles in Settings']];
    const shown = profiles.some((p) => p.name === pick) ? pick : 'default';
    profile = createSelect('Profile', options, shown, { cls: 'ec-ws-sel' });
    profile.addEventListener('change', () => {
      if (profile.value === EDIT) { drawProfiles(shown); openSettings('profiles'); return; }
      try { localStorage.setItem('cuse.profile', profile.value); } catch { /* only for now */ }
      drawProfiles(profile.value); syncSignIns(); syncBrowserNote(); countOn();
    });
    clear(profileSlot, h('span', { class: 'nt-hint' }, 'Profile'), profile);
  }
  // Tick A (docs/designs/bridge.md 4): this task only, off for every new task, never remembered.
  const locks = state.info?.locks || {};
  const signIns = h('input', { type: 'checkbox' });
  const signInsWhy = h('span', { class: 'nt-hint' });
  const syncSignIns = () => {
    const hidden = browserOf() === 'headless', org = locks.security_auto === false;
    signIns.disabled = hidden || org;
    if (signIns.disabled) signIns.checked = false;
    signInsWhy.textContent = org ? 'Set by your organization.' : where === 'headless' ? 'Only in a visible browser: not in a headless task.' : hidden ? 'Only in a visible browser: this profile uses the hidden one.' : 'Your saved sign-ins, in this task only.';
  };
  const browserNote = h('p', { class: 'nt-hint warn', hidden: true }, icon('alert'), 'This profile uses your current browser. It is experimental: a separate browser keeps tasks apart.');
  const syncBrowserNote = () => { browserNote.hidden = browserOf() !== 'everyday'; };
  drawProfiles(); syncSignIns(); syncBrowserNote();
  get('/api/profiles').then((list) => {
    if (!Array.isArray(list) || !list.length) return;
    profiles = list; drawProfiles(); syncSignIns(); syncBrowserNote();
  }).catch(() => {});
  // Tick B (bridge.md 4): administrator commands in this task only; off for every new task.
  const admin = h('input', { type: 'checkbox', disabled: locks.admin_helper === false });
  const adminWhy = h('span', { class: 'nt-hint' }, locks.admin_helper === false
    ? 'Set by your organization.'
    : 'Windows asks once; safety checks still apply.');
  // Tick D (internal notes): solve CAPTCHAs and bot checks in this task only; off for every new task.
  const botsAlways = Number(cfg.limits?.bot_checks || 0) !== 0, botsOrg = locks.bot_checks === false;
  const bots = h('input', { type: 'checkbox', checked: botsAlways && !botsOrg, disabled: botsAlways || botsOrg });
  const botsWhy = h('span', { class: 'nt-hint' }, botsOrg ? 'Set by your organization.'
    : botsAlways ? 'On for every task (Settings › Workspace).'
    : 'May break a site’s terms or get you blocked.');
  // Plan mode (internal notes, 5): this task only; off for every new task.
  const planFirst = h('input', { type: 'checkbox' });
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const start = h('button', { class: 'ec-send', type: 'button', onclick: () => go(), 'aria-label': 'Start task', 'aria-keyshortcuts': 'Enter', title: 'Start task (Enter)' }, icon('arrowUp'));
  // "/" lists the custom commands (the server expands "/name args"); files and images attach
  // with the paperclip, by dropping on the card or by pasting, into the chosen working folder.
  const menu = slashMenu(goalEl, { workdir: () => chosenFolder() });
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
  const mic = microphone({ insert: (t) => insertAt(goalEl, t), onError: (t) => { err.textContent = t; err.hidden = false; } });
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
        goal: text + att.suffix(), mode: mode.value, workdir: chosenFolder(), driver: model.model || undefined,
        effort: model.effort || undefined,
        sign_ins: signIns.checked && !signIns.disabled ? true : undefined,
        admin: admin.checked && !admin.disabled ? true : undefined,
        bot_checks: bots.checked && !botsOrg ? true : undefined, plan: planFirst.checked ? true : undefined, profile: sentProfile(),
        headless: where === 'settings' ? undefined : where === 'headless',
      });
      writeDraft(null); att.clear();
    } catch (e) { glideFrom = null; err.hidden = false; start.disabled = false;
      clear(err, e.message, ...(keyTrouble(e.message) ? [' ', button('Open Models and keys', () => openSettings('models'), { kind: 'link' })] : [])); }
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
  // Task options (profiles-app.md): what this one task may do beyond its profile. Each is off for
  // every new task; the button says how many are on.
  const tick = (box, label, why) => h('label', { class: 'check to-row' }, box, h('span', { class: 'to-label' }, label), why);
  // Sub-agents (side-chats-forks-tasks.md, part 2): Chain or Loop writes the instruction into the
  // prompt; the agent then calls delegate with it, so the gate sees the same call as for any delegate.
  let subMode = 'single', lastInstr = '', onSub = () => {};
  const chainSteps = h('textarea', { class: 'input', rows: '3', placeholder: 'One step per line. {prev} stands for the answer of the step before', 'aria-label': 'Chain steps, one per line' });
  const loopTask = h('input', { class: 'input', type: 'text', placeholder: 'The task to run again', 'aria-label': 'Loop task' });
  const loopUntil = h('input', { class: 'input', type: 'text', placeholder: 'Stop when this is true of the last answer', 'aria-label': 'Loop stops when' });
  const loopMax = h('input', { class: 'input to-max', type: 'number', min: '1', max: '8', value: '3', 'aria-label': 'Most rounds' });
  const chainBox = h('div', { class: 'to-sub-body', hidden: true }, chainSteps, h('p', { class: 'nt-hint' }, 'Each step is a fresh sub-agent, up to 6 steps.'));
  const loopBox = h('div', { class: 'to-sub-body', hidden: true }, loopTask, loopUntil,
    h('label', { class: 'to-max-row' }, h('span', null, 'At most'), loopMax, h('span', null, 'rounds (up to 8)')));
  const subError = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const instruction = () => {
    if (subMode === 'chain') {
      const steps = chainSteps.value.split('\n').map((x) => x.trim()).filter(Boolean).slice(0, 6);
      if (!steps.length) return '';
      return `Use delegate with chain: ${steps.map((x, i) => `${i + 1}) ${x}`).join(' ')}. Each step is a fresh sub-agent; {prev} in a step is the answer of the step before it.`;
    }
    const task = loopTask.value.trim(), until = loopUntil.value.trim();
    if (!task || !until) return '';
    const n = Math.min(8, Math.max(1, parseInt(loopMax.value, 10) || 3));
    return `Use delegate with loop: task "${task}", until "${until}", max_rounds ${n}. The same sub-agent runs again with {prev} as the last answer until that is true.`;
  };
  const writeInstruction = () => {
    const ins = instruction();
    subError.hidden = !!ins;
    if (!ins) { subError.textContent = subMode === 'chain' ? 'Write at least one step first.' : 'Write the task and when to stop first.'; return; }
    let v = goalEl.value;
    if (lastInstr && v.includes(lastInstr)) v = v.replace(lastInstr, '').trim();
    goalEl.value = v ? `${v}\n\n${ins}` : ins;
    lastInstr = ins;
    goalEl.dispatchEvent(new Event('input'));
    goalEl.focus();
  };
  const subWrite = h('button', { class: 'btn small', type: 'button', onclick: writeInstruction }, 'Write into the prompt');
  const subPick = segmented('Sub-agents', [['single', 'Single'], ['chain', 'Chain'], ['loop', 'Loop']], 'single', (k) => {
    subMode = k; chainBox.hidden = k !== 'chain'; loopBox.hidden = k !== 'loop'; subWrite.hidden = k === 'single'; subError.hidden = true; onSub();
  });
  subWrite.hidden = true;
  const subRow = h('div', { class: 'to-sub' },
    h('div', { class: 'to-sub-head' }, h('span', { class: 'to-label' }, 'Sub-agents'), subPick,
      h('span', { class: 'nt-hint' }, 'Single: as the agent decides. Chain and Loop add an instruction to the prompt.')),
    chainBox, loopBox, h('div', { class: 'to-sub-foot' }, subError, subWrite));
  const whereHint = h('span', { class: 'nt-hint', 'aria-live': 'polite' }, WHERE.settings);
  const whereRow = h('div', { class: 'to-sub-head to-where' }, h('span', { class: 'to-label' }, 'Where it works'),
    segmented('Where it works', [['settings', 'As in Settings'], ['headless', 'Headless'], ['screen', 'On screen']], 'settings', (k) => {
      where = k; whereHint.textContent = WHERE[k]; syncSignIns(); syncBrowserNote(); onSub();
    }), whereHint);
  const more = h('details', { class: 'to-panel' },
    h('summary', null, 'Task options'),
    h('div', { class: 'to-head' }, h('span', { class: 'to-title' }, 'This task only'), profileSlot),
    h('div', { class: 'to-list' },
      whereRow,
      tick(planFirst, 'Plan first, then wait for my approval', h('span', { class: 'nt-hint' }, 'Nothing changes until you approve it.')),
      tick(signIns, 'Handle sign-ins and codes', signInsWhy),
      tick(admin, 'Allow administrator commands', adminWhy),
      state.info?.editions?.bot_checks === false ? null  // public edition (internal notes)
        : tick(bots, 'Solve CAPTCHAs and bot checks', botsWhy),
      subRow),
    browserNote);
  el = { goal: goalEl };
  // The empty conversation (app-v4.md, section 2; reference.html "empty"): one question, the
  // composer centred in the page, and under it the workspace, its folder and the profile. The
  // task's own options fold under "Task options".
  // The folder is not a line of its own: it is the picker's tooltip and each workspace's hint.
  const syncFolder = () => { wsSlot.title = chosenFolder(); };
  afterWs = syncFolder;
  const moreCount = h('span', { class: 'ec-more-n', hidden: true });
  const moreBtn = h('button', { class: 'ec-more', type: 'button', 'aria-label': 'Task options', title: 'Task options', 'aria-expanded': 'false', onclick: () => { more.open = !more.open; moreBtn.setAttribute('aria-expanded', String(more.open)); } }, icon('sliders'), h('span', null, 'Task options'), moreCount);
  more.classList.add('ec-details');
  more.addEventListener('toggle', () => moreBtn.setAttribute('aria-expanded', String(more.open)));
  const countOn = () => {
    const n = [planFirst, signIns, admin, bots].filter((b) => b.checked && !b.disabled).length + (sentProfile() ? 1 : 0) + (subMode !== 'single' ? 1 : 0) + (where !== 'settings' ? 1 : 0);
    moreCount.hidden = !n; moreCount.textContent = String(n);
  };
  onSub = countOn;
  more.addEventListener('change', countOn); countOn();
  const box = h('div', { class: 'ec-composer' },
    menu.root,
    att.chips,
    h('div', { class: 'ec-row' },
      h('span', { class: 'ec-glyph pglyph', 'aria-hidden': 'true', hidden: !promptGlyph() }, promptGlyph()),
      h('div', { class: 'ec-field' }, menu.field)),
    // What goes in and where it runs at the left, how it runs at the right.
    h('div', { class: 'ec-row ec-opts' }, att.button, att.input, mic.button, wsSlot, moreBtn, h('span', { class: 'spacer' }), mode, model, start));
  // The site's grid behind this screen only, and the type-to-pixel run above the question
  // (docs/designs/app-site-design.md, section 3).
  const ec = h('div', { class: 'ec' });
  ec.append(pixelGrid(ec), h('div', { class: 'ec-inner' },
    h('div', { class: 'ec-hero' }, hero()),
    h('p', { class: 'ec-q' }, 'What should happen?'),
    box,
    wsForm,
    priceNote,
    err,
    more));
  clear(root, ec);
  att.wire(box);
  syncFolder();
  // The workspace picker is redrawn when the list arrives; the folder line follows it.
  root.scrollTop = 0;
  requestAnimationFrame(() => { grow(); if (!document.querySelector('.scrim')) goalEl.focus(); });
  // The first measure can come before the font or the composer's width settles: measure again then.
  document.fonts?.ready.then(grow);
  new ResizeObserver(() => grow()).observe(box);
  // The options are a layer: the screen gets as much longer as they reach below it, so it scrolls to
  // their last row and nothing above them moves.
  const room = () => {
    const below = more.open ? more.getBoundingClientRect().bottom - ec.getBoundingClientRect().top + 24 - root.clientHeight : 0;
    ec.style.setProperty('--ec-room', `${Math.max(0, Math.ceil(below))}px`);
  };
  more.addEventListener('toggle', room);
  const fits = new ResizeObserver(room); [root, more, box].forEach((n) => fits.observe(n));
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
