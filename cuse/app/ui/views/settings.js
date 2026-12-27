// Settings: a page with sections. Models and keys, Permissions, Limits, Memory, Skills, About.
import { createSelect } from '../ui/select.js';
import { segmented } from '../ui/segmented.js';
import { h, clear, button, iconButton, copyText } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, MODES, GLYPHS } from '../store.js';
import { get, put, post, del, enc } from '../api.js';
import { toast, refreshInfo, closeSettings, setTheme, setFrame, setLayout, setReduceMotion, setGlyph } from '../app.js';
import { skeleton, errorBox } from './run.js';
import { browserKeyName, KEYS } from '../ui/keys.js';
import { keyField } from '../ui/keyfield.js';
import { showResult, openDiagnostics } from './sheets.js';
import { automationsPage } from './automations.js';
import { lookSection } from './looks.js';
import { programSections } from './programs.js';
import { glide } from '../ui/glide.js';
import { qrMatrix } from '../vendor/qrcode.js';
import { byHand, confirmByHand, editedByHand, armKey } from '../ui/gesture.js';
import { createDrafts, watchDrafts } from '../ui/drafts.js';
import { noPrice } from '../ui/left.js';

// Each page with the group it stands in, in the order shown.
const SECTIONS = [
  ['models', 'Models and keys', 'cpu', 'Agent'], ['profiles', 'Profiles', 'sliders', 'Agent'], ['memory', 'Memory', 'bookmark', 'Agent'], ['skills', 'Skills', 'book', 'Agent'], ['limits', 'Limits', 'gauge', 'Agent'],
  ['permissions', 'Permissions', 'shield', 'Safety'], ['trust', 'Trust', 'check', 'Safety'], ['signins', 'Sign-ins', 'key', 'Safety'],
  ['devices', 'Devices', 'globe', 'Connections'], ['channels', 'Channels', 'send', 'Connections'], ['connections', 'Hooks and MCP', 'branch', 'Connections'], ['plugins', 'Plugins', 'layers', 'Connections'],
  ['workspace', 'Workspace', 'folder', 'App'], ['automations', 'Automations', 'clock', 'App'], ['appearance', 'Appearance', 'sun', 'App'], ['about', 'About', 'info', 'App'],
];
// Where the agent browses, with what each choice means for the person.
export const BROWSERS = [
  ['headless', 'Hidden browser', 'Nothing on screen; no access to your sign-ins'],
  ['own', 'Separate visible browser', 'A window of its own you can watch; your profile untouched'],
  ['everyday', 'Your current browser (experimental)', 'Your tabs and sign-ins are in reach. Less isolated'],
];
const ROLES = { driver: 'Main model', strong: 'For hard steps', helper: 'Sub-agents', checker: 'Checks the result', vision: 'Reads the screen' };

let el = {};
// Edits not saved yet stay through a change of section, of window and a closed Settings (ui/drafts.js).
const drafts = createDrafts(() => render());

// Settings floats over the place it was opened from (internal notes, "Less, and a new way
// around"): a panel from the right with its own sections; the task or Harness stays beneath.
// Esc, the close button or a press on the shade closes it, and focus goes back to where it was.
export function mountSettings() {
  el.root = h('div', { class: 'settings', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Settings' });
  el.shade = h('div', { class: 'set-shade', hidden: true, onmousedown: (ev) => { if (ev.target === el.shade) closeSettings(); } }, el.root);
  el.root.addEventListener('keydown', (ev) => { if (ev.key === 'Tab') trapIn(ev, el.root); });
  document.getElementById('layer').append(el.shade);
  watchDrafts(el.root, drafts);
  on(['view', 'section'], render);
  // Limits is read anew on new info only while it holds no unsaved change; the others keep theirs (drafts).
  on(['info'], () => { if (state.view === 'settings' && ['models', 'permissions', 'limits', 'workspace', 'about'].includes(state.section) && !(state.section === 'limits' && el.page && drafts.dirty(el.page))) render(); });
}

let before = null;
function render() {
  const open = state.view === 'settings';
  const was = !el.shade.hidden;
  if (el.page && el.section) drafts.hold(el.section, el.page);
  const active = document.activeElement;
  el.shade.hidden = !open;
  // The task or Harness beneath is out of reach; the title bar stays live (a place there closes Settings).
  document.querySelector('.frame').toggleAttribute('inert', open);
  if (!open) { if (was && before && document.contains(before)) before.focus({ preventScroll: true }); before = null; return; }
  if (!was) { before = document.activeElement; requestAnimationFrame(() => el.root.querySelector('.set-link.on')?.focus({ preventScroll: true })); }
  // The page is rebuilt: a section link that had focus gets it back (it was lost to <body>).
  const had = document.activeElement?.closest?.('.set-nav') ? document.activeElement.dataset.k || 'back' : null;
  const list = h('div', { class: 'set-list' }, SECTIONS.map(([k, label, ic, name], i) => [name !== SECTIONS[i - 1]?.[3] ? h('h3', null, name) : null, h('button', {
      class: `set-link${state.section === k ? ' on' : ''}`, type: 'button', 'aria-current': state.section === k ? 'page' : null,
      onclick: () => set({ section: k }), dataset: { k },
    }, icon(ic), h('span', null, label), k !== state.section && drafts.waiting(k).length ? unsaved() : null)]));
  const nav = h('nav', { class: 'set-nav', 'aria-label': 'Settings sections' },
    h('div', { class: 'set-head' }, h('h2', { class: 'set-name' }, 'Settings'), iconButton('x', 'Close settings (Esc)', closeSettings)),
    list);
  // A rebuild of the same section (new info on coming back to the window) keeps the scroll:
  // the old height is held while parts that load later fill in, then let go.
  const oldScroll = el.root.querySelector('.set-scroll');
  const keep = was && el.section === state.section && oldScroll ? { top: oldScroll.scrollTop, height: el.page.offsetHeight } : null;
  el.section = state.section;
  el.page = h('div', { class: 'set-page' });
  const scroller = h('div', { class: 'set-scroll' }, el.page);
  // The highlight glides from the page before to this one, though the list is drawn anew.
  const from = was ? el.list : null, y = from?.scrollTop;
  clear(el.root, nav, scroller);
  if (from) { list.setAttribute('style', from.getAttribute('style') || ''); list.dataset.glide = 'on'; list.scrollTop = y; void list.offsetWidth; }
  el.list = list;
  const here = list.querySelector('.set-link.on');
  glide(list, here); here?.scrollIntoView({ block: 'nearest' });
  if (keep) {
    const page = el.page;
    page.style.minHeight = `${keep.height}px`;
    scroller.scrollTop = keep.top;
    setTimeout(() => { if (el.page === page) page.style.minHeight = ''; }, 1500);
  }
  const title = SECTIONS.find(([k]) => k === state.section)?.[1] || '';
  el.page.append(h('h1', { class: 'set-title' }, title));
  const drawn = ({ models, permissions, signins, devices, channels, trust, limits, workspace, profiles: profilesPage, memory, skills, connections, automations: () => automationsPage(el.page), plugins, appearance, about })[state.section]?.();
  const page = el.page, k = state.section;
  const back = () => {
    if (el.page !== page) return;
    drafts.place(k, page);
    if (active && active !== document.activeElement && page.contains(active)) active.focus({ preventScroll: true });
  };
  back();
  Promise.resolve(drawn).then(back, back);         // parts that are drawn once their data is read
  if (keep) scroller.scrollTop = keep.top;
  if (had) (nav.querySelector(`[data-k="${had}"]`) || nav.querySelector('.set-link.on'))?.focus();
}

function trapIn(ev, box) {
  const f = [...box.querySelectorAll('button,input,textarea,select,a[href],[tabindex]:not([tabindex="-1"])')].filter((x) => !x.disabled && x.offsetParent);
  if (!f.length) return;
  const first = f[0], last = f[f.length - 1];
  if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
}

const section = (title, ...kids) => h('section', { class: 'set-section' }, title ? h('h2', null, title) : null, kids);
const field = (label, control, hint) => h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), control, hint ? h('span', { class: 'small muted' }, hint) : null);
/** A section whose every change is saved as it is made: nothing in it can be left unsaved. */
const savesAtOnce = (title, ...kids) => { const s = section(title, ...kids); s.dataset.saves = ''; return s; };
const fail = (e) => toast(e.message, 'error');
// What the organization's policy file locks (GET /api/state `locks`); shown greyed, never editable.
const locks = () => state.info?.locks || {};
const ORG = 'Set by your organization';
const orgNote = () => h('p', { class: 'small muted org-set' }, icon('shield'), ORG);
const MODE_KEYS = ['plan', 'ask', 'edits', 'goal'];
const LOCK_WORDS = {
  mode_max: (v) => `Mode at most: ${v}`, toolsets_denied: (v) => `Tool sets off: ${v.join(', ')}`,
  sandbox_shell: (v) => `Shell sandbox: ${v}`, providers_allowed: (v) => `Providers allowed: ${v.join(', ') || 'none'}`,
  mcp_servers_allowed: (v) => `MCP servers allowed: ${v.join(', ') || 'none'}`, plugins_allowed: (v) => `Plugins allowed: ${v.join(', ') || 'none'}`,
  project_trust: (v) => v ? 'Project hooks and servers may be trusted' : 'Project hooks and servers may not be trusted',
  remote: (v) => v ? 'Remote access allowed' : 'Remote access off', security_auto: (v) => v ? 'Sign-ins may be handled' : 'Sign-ins may not be handled by the agent',
  admin_helper: (v) => v ? 'Administrator helper allowed' : 'Administrator helper off',
  free_mode: (v) => v ? 'Free mode may be turned on' : 'Free mode is kept off',
  unreadable: () => 'The organization file could not be read, so the safest choice is used',
};

const unsaved = () => h('i', { class: 'set-unsaved', role: 'img', 'aria-label': 'Unsaved changes', title: 'Unsaved changes' });

async function saveSettings(patch, what) {
  const saved = drafts.saving();
  try { await put('/api/settings', patch); saved(); await refreshInfo(); toast(`${what} saved.`); }
  catch (e) { fail(e); }
}

// --- Models and keys ---

function models() {
  const info = state.info;
  if (!info) return el.page.append(skeleton(5));
  el.page.append(h('p', { class: 'muted' }, 'Keys are stored encrypted for your Windows account. The app only knows whether one is saved.'));
  el.page.append(section('Providers', h('div', { class: 'providers' }, info.providers.map(providerCard))));
  const cfg = info.config.models || {};
  const inputs = {};
  const rows = Object.keys({ ...ROLES, ...cfg }).map((role) => {
    inputs[role] = h('input', { class: 'input mono', type: 'text', value: (cfg[role] || []).join(', '), spellcheck: 'false', 'aria-label': `${ROLES[role] || role} models` });
    return h('div', { class: 'role-row' }, h('div', null, h('div', null, ROLES[role] || role), h('div', { class: 'small muted mono' }, role)), inputs[role]);
  });
  el.page.append(section('Model for each role',
    h('p', { class: 'small muted' }, 'As provider:model. List more than one, separated by commas, to fall back in order.'),
    h('div', { class: 'roles' }, rows),
    reviewerNote(cfg),
    h('div', { class: 'row' }, button('Save models', () => {
      const m = {};
      for (const [r, i] of Object.entries(inputs)) m[r] = i.value.split(',').map((x) => x.trim()).filter(Boolean);
      saveSettings({ models: m }, 'Models');
    }, { kind: 'primary' }))));
  return Promise.all([effortBlock(), pricingBlock()]);
}

// The reviewer of a finish runs on the checker's first chat model (docs/designs/verification.md, 5):
// a different model from the driver's catches more of the driver's own mistakes.
function reviewerNote(cfg) {
  const driver = (cfg.driver || [])[0];
  const chat = (cfg.checker || []).find((s) => !s.startsWith('jev:')) || driver;
  return h('p', { class: 'small muted' }, chat && chat === driver
    ? `The reviewer that checks a finished result runs on ${chat}, the same model as the main model. A different chat model in "Checks the result" is a better second pair of eyes.`
    : `The reviewer that checks a finished result runs on ${chat || 'the checker'}, a different model from the main model.`);
}

// How hard each role thinks. "Default" writes nothing, so the provider's own default applies.
const EFFORT_ROLES = [['driver', 'Main model'], ['strong', 'For hard steps'], ['checker', 'Checks the result'], ['helper', 'Sub-agents']];
const EFFORT_LEVELS = [
  ['default', 'Default', 'The provider decides'], ['off', 'Off', 'No extra thinking. Fastest and cheapest'],
  ['low', 'Low', 'A little thought before each step'], ['medium', 'Medium', 'Balanced. Slower, more reasoning tokens'],
  ['high', 'High', 'Thinks hardest. Slowest, costs the most'],
];

// The price calendar (docs/designs/price-calendar.md): each model's prices, peak hours and free
// days, shipped for DeepSeek, any model's from cuse.toml. A card per model; Reset returns it to
// what cuse ships.
const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
async function pricingBlock() {
  const slot = h('div', null, skeleton(2));
  el.page.append(section('Prices and off-peak hours',
    h('p', { class: 'small muted' }, 'What each model costs, in US dollars per million tokens, and when its lower price applies. Free days have no peak hours. Times are UTC.'), slot));
  let data;
  try { data = await get('/api/pricing'); }
  catch (e) { return clear(slot, errorBox(`Prices could not be loaded. ${e.message}`, () => render())); }
  const draw = (d) => {
    drafts.hold('models', slot);
    clear(slot, h('div', { class: 'price-cards' }, d.models.map((m) => priceCard(m, draw))), addModel(draw));
    drafts.place('models', slot);
  };
  draw(data);
}

function priceCard(m, draw) {
  const v = m.values || {};
  const triple = (vals, label) => h('div', { class: 'price-triple', role: 'group', 'aria-label': label },
    ['Cache hit', 'Cache miss', 'Output'].map((name, i) => h('label', { class: 'price-in' }, h('span', { class: 'small muted' }, name),
      h('input', { class: 'input mono', type: 'number', min: '0', step: 'any', value: vals ? vals[i] : '', 'aria-label': `${label}, ${name.toLowerCase()}` }))));
  const peakIn = triple(v.peak, `${m.model} peak price`);
  const offIn = triple(v.off_peak, `${m.model} off-peak price`);
  const hours = h('input', { class: 'input mono', type: 'text', value: (v.peak_hours_utc || []).join(', '), spellcheck: 'false', placeholder: '01:00-04:00, 06:00-10:00', 'aria-label': `${m.model} peak hours, UTC` });
  const days = WEEKDAYS.map((d, i) => h('label', { class: 'price-day' }, h('input', { type: 'checkbox', checked: (v.peak_weekdays || []).includes(i + 1), 'aria-label': `${m.model} peak on ${d}` }), d));
  const free = h('textarea', { class: 'input mono price-free', rows: 5, spellcheck: 'false', 'aria-label': `${m.model} free days, one per line` });
  free.value = (v.free_days || []).join('\n');
  const nums = (box) => [...box.querySelectorAll('input')].map((i) => i.value.trim());
  const read = () => {
    const out = {};
    const p = nums(peakIn), o = nums(offIn);
    if (p.some((x) => x === '')) throw new Error('Give all three peak prices.');
    out.peak = p.map(Number);
    out.off_peak = o.every((x) => x === '') ? null : o.map(Number);
    if (out.off_peak && o.some((x) => x === '')) throw new Error('Give all three off-peak prices, or none.');
    out.peak_hours_utc = hours.value.split(',').map((x) => x.trim()).filter(Boolean);
    out.peak_weekdays = days.map((d, i) => (d.firstChild.checked ? i + 1 : 0)).filter(Boolean);
    out.free_days = free.value.split(/\s+/).map((x) => x.trim()).filter(Boolean);
    return out;
  };
  const save = async (body, what) => {
    const saved = drafts.saving();
    try { const d = await put('/api/pricing', { [m.model]: body }); saved(); draw(d); toast(what); } catch (e) { fail(e); }
  };
  const changed = (m.own || []).length > 0;
  return h('div', { class: 'provider price-card', dataset: { draft: `price:${m.model}` } },
    h('div', { class: 'provider-head' },
      h('div', null, h('div', { class: 'provider-name mono' }, m.model),
        h('div', { class: 'small muted' }, `${(v.free_days || []).length} free days`)),
      h('span', { class: 'spacer' }),
      h('span', { class: 'pill' }, m.shipped ? (changed ? 'Changed' : 'As shipped') : 'Your own')),
    h('div', { class: 'price-grid' },
      h('div', { class: 'small' }, 'Peak price'), peakIn,
      h('div', { class: 'small' }, 'Off-peak price'), offIn,
      h('div', { class: 'small' }, 'Peak hours (UTC)'), hours,
      h('div', { class: 'small' }, 'Peak weekdays'), h('div', { class: 'price-days' }, days),
      h('div', { class: 'small' }, 'Free days'), free),
    h('div', { class: 'row' },
      button('Save', () => { let body; try { body = read(); } catch (e) { return fail(e); } save(body, `Prices for ${m.model} saved.`); }),
      m.shipped && changed ? button('Reset to shipped', () => save(Object.fromEntries((m.own || []).map((k) => [k, null])), `Prices for ${m.model} reset.`), { kind: 'quiet' }) : null));
}

function addModel(draw) {
  const name = h('input', { class: 'input mono', type: 'text', spellcheck: 'false', placeholder: 'provider:model', 'aria-label': 'Model to price', dataset: { nodraft: '' } });
  return h('div', { class: 'row' }, name, button('Add a model', async () => {
    const model = name.value.trim();
    if (!model) return name.focus();
    try { draw(await put('/api/pricing', { [model]: { peak: [0, 0, 0] } })); toast(`${model} added. Set its prices and save.`); } catch (e) { fail(e); }
  }, { kind: 'quiet' }));
}

async function effortBlock() {
  const slot = h('div', null, skeleton(2));
  el.page.append(section('Effort', h('p', { class: 'small muted' }, 'How hard the model thinks. Higher is slower and costs more reasoning tokens. A task can override this for its next request.'), slot));
  let current;
  try { current = (await get('/api/settings')).effort || {}; }
  catch (e) { return clear(slot, errorBox(`Effort could not be loaded. ${e.message}`, () => render())); }
  const picks = {};
  clear(slot, h('div', { class: 'set-effort' }, EFFORT_ROLES.map(([role, label]) => {
    picks[role] = createSelect(`${label} effort`, EFFORT_LEVELS, current[role] || 'default');
    return h('div', { class: 'effort-row' }, h('div', null, h('div', null, label), h('div', { class: 'small muted mono' }, role)), picks[role]);
  })), h('div', { class: 'row' }, button('Save effort', () => {
    const out = {};
    for (const [role, sel] of Object.entries(picks)) out[role] = sel.value;
    saveSettings({ effort: out }, 'Effort');
  }, { kind: 'primary' })));
}

function providerCard(p) {
  const result = h('div', { class: 'test-result', role: 'status' });
  let addr;
  const needsKey = p.needs_key ?? p.kind !== 'ollama';
  const key = needsKey ? h('input', { class: 'input', type: 'password', autocomplete: 'off', spellcheck: 'false', placeholder: p.has_key ? 'Paste a new key to replace it' : 'Paste the API key', 'aria-label': `${p.name} API key` }) : null;
  const test = button('Test', async (ev) => {
    const btn = ev.currentTarget; btn.disabled = true; showResult(result, null);
    try { showResult(result, await post(`/api/providers/${enc(p.name)}/test`)); } catch (e) { showResult(result, { ok: false, detail: e.message }); }
    btn.disabled = false;
  }, { kind: 'quiet' });
  const allowed = locks().providers_allowed;
  if (allowed && !allowed.includes(p.name)) return h('div', { class: 'provider locked', title: ORG },
    h('div', { class: 'provider-head' }, h('strong', null, p.name)), orgNote());
  return h('div', { class: 'provider', dataset: { draft: `provider:${p.name}` } },
    h('div', { class: 'provider-head' },
      h('div', null, h('div', { class: 'provider-name' }, p.name), h('div', { class: 'small muted mono' }, p.url)),
      h('span', { class: 'spacer' }),
      needsKey ? h('span', { class: `pill${p.has_key ? ' ok' : ''}` }, p.has_key ? 'Key saved' : 'No key') : h('span', { class: 'pill' }, 'Local, no key')),
    needsKey ? h('div', { class: 'row' }, key,
      button('Save key', async () => {
        if (!key.value.trim()) return key.focus();
        const saved = drafts.saving();
        try { await put(`/api/keys/${enc(p.name)}`, { key: key.value.trim() }); key.value = ''; saved(); await refreshInfo(); toast(`Key for ${p.name} saved.`); } catch (e) { fail(e); }
      }),
      p.has_key ? button('Remove key', async () => {
        try { await del(`/api/keys/${enc(p.name)}`); await refreshInfo(); toast(`Key for ${p.name} removed.`); } catch (e) { fail(e); }
      }, { kind: 'quiet' }) : null,
      test) : h('div', { class: 'row' }, addr = h('input', { class: 'input mono', type: 'text', value: p.url, spellcheck: 'false', 'aria-label': `${p.name} address` }),
      button('Save address', async () => {
        const saved = drafts.saving();
        try { await put('/api/settings', { providers: { [p.name]: { kind: p.kind, url: addr.value.trim() } } }); saved(); await refreshInfo(); toast(`Address for ${p.name} saved.`); } catch (e) { fail(e); }
      }), test),
    result);
}

// --- Permissions ---

// yolo-mode.md: YOLO is full auto saved with yolo = true; only this page or a real terminal sets it.
const MODE_INFO = [...MODES, ['yolo', 'YOLO', 'Full auto, and cuse keys install answers its own yes: you see only the Windows prompt. Set only here on the PC or in a terminal, never by a run.']];
const LISTS = [['deny', 'Never allow', 'Blocked whatever the goal says.'], ['ask', 'Ask first', 'Always waits for your answer.'], ['allow', 'Allow', 'Never asked about.']];

async function permissions() {
  const cfg = state.info?.config || {};
  const cap = locks().mode_max;
  const over = (k) => cap && MODE_KEYS.indexOf(k === 'yolo' ? 'goal' : k) > MODE_KEYS.indexOf(cap);
  const now = cfg.mode === 'goal' && cfg.yolo ? 'yolo' : cfg.mode;
  const lockRows = Object.entries(locks()).map(([k, v]) => LOCK_WORDS[k]?.(v)).filter(Boolean);
  if (lockRows.length) el.page.append(section(ORG, h('ul', { class: 'org-locks' }, lockRows.map((t) => h('li', { class: 'muted' }, t)))));
  const radios = h('div', { class: 'radios', role: 'radiogroup', 'aria-label': 'Mode' }, MODE_INFO.map(([k, t, d]) =>
    h('label', { class: `radio${over(k) ? ' locked' : ''}`, title: over(k) ? ORG : null }, h('input', { type: 'radio', name: 'mode', value: k, checked: now === k, disabled: over(k) }),
      h('span', null, h('span', { class: 'radio-title' }, t), h('span', { class: 'small muted' }, d)))));
  el.page.append(section('Mode', radios, cap ? orgNote() : null, h('div', { class: 'row' }, button('Save mode', () => {
    const v = radios.querySelector('input:checked')?.value;
    // Only a body that names yolo is the PC's alone (phone_router); leaving goal clears it on the server.
    if (v) saveSettings(v === 'yolo' ? { mode: 'goal', yolo: true } : v === 'goal' && cfg.yolo ? { mode: 'goal', yolo: false } : { mode: v }, 'Mode');
  }, { kind: 'primary' }))));
  // docs/designs/sandbox.md: what shell_run and bash_run may touch. On for Windows by default;
  // the organization may pin it on (locks().sandbox_shell).
  const sand = cfg.sandbox || {};
  const sandboxForced = locks().sandbox_shell === 'on';
  const shellPick = createSelect('Shell commands', [
    ['on', 'In the sandbox', 'Only the working folder and a temp folder, no network.'],
    ['off', 'Outside the sandbox', 'Runs as you, with everything you can reach.'],
    ['docker', 'In a Docker container', 'A throwaway container with only the working folder mounted.'],
  ], sand.shell || 'off', { cls: 'input' });
  shellPick.disabled = sandboxForced;
  el.page.append(section('Shell sandbox',
    h('p', { class: 'small muted' }, 'What shell_run and bash_run may touch. On by default on Windows; if the sandbox cannot start, the command does not run.'),
    field('Shell commands', shellPick),
    sandboxForced ? orgNote() : null,
    h('div', { class: 'row' }, button('Save sandbox', () => saveSettings({ sandbox: { shell: shellPick.value } }, 'Shell sandbox'), { kind: 'primary' }))));
  freeMode();
  const rules = h('div', null, skeleton(4));
  el.page.append(section('Rules', h('p', { class: 'small muted' }, 'One rule per line: a kind of action, like “purchase”, or a tool with what it may not touch in brackets, like “shell_run(Remove-Item *)” or “browser_*(*mybank.com*)”. * stands for anything. Never allow wins over the others.'), rules));
  let policy;
  try { policy = await get('/api/policy'); }
  catch (e) { return clear(rules, errorBox(`The rules could not be loaded. ${e.message}`, () => render())); }
  const editors = {};
  clear(rules, h('div', { class: 'rule-lists' }, LISTS.map(([k, t, d]) => {
    editors[k] = ruleList(policy[k] || [], t);
    return h('div', { class: 'rule-list' }, h('h3', null, t), h('p', { class: 'small muted' }, d), editors[k].root);
  })), h('div', { class: 'row' }, button('Save rules', async () => {
    const body = {}; for (const k of Object.keys(editors)) body[k] = editors[k].values();
    const saved = drafts.saving();
    try { await put('/api/policy', body); saved(); toast('Rules saved.'); } catch (e) { fail(e); }
  }, { kind: 'primary' })));
}

// Free mode (docs/designs/free-mode.md): one switch sets every rule in policy.toml to allow; a rule
// written there by hand still wins. The two injection defences stay on unless turned off here.
// Laptop only: PUT /api/policy/free is never reachable from a phone.
const DEFENCE_TEXT = {
  strip_addressed: ['Cut page text addressed to AI agents', 'A page cannot give the agent orders in its text.'],
  injection_guard: ['Trace page text that leaves this PC', 'Asks before page text is sent on, or a page picks where your data goes.'],
};
async function freeMode() {
  const slot = h('div', { dataset: { saves: '' } }, skeleton(2));
  el.page.append(section('Free mode', slot));
  let p;
  try { p = (await get('/api/policy')).free; }
  catch (e) { return clear(slot, errorBox(`Free mode could not be loaded. ${e.message}`, () => render())); }
  if (!p) return clear(slot, h('p', { class: 'small muted' }, 'This version of cuse has no free mode.'));
  const org = locks().free_mode === false;
  const save = async (body, what, box) => {              // refused: the switch shows again what holds
    try { await put('/api/policy/free', body); toast(`${what} saved.`); render(); } catch (e) { box.checked = !box.checked; fail(e); }
  };
  const sw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: p.on, disabled: org,
    'aria-label': 'Free mode', onchange: (ev) => save({ on: ev.target.checked }, 'Free mode', ev.target) });
  const rows = Object.entries(p.defences || {}).map(([name, on]) => {
    const [label, hint] = DEFENCE_TEXT[name] || [name, ''];
    const box = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: on, 'aria-label': label,
      onchange: (ev) => save({ defences: { [name]: ev.target.checked } }, label, ev.target) });
    return field(label, box, on ? hint : 'Off: a web page can give the agent orders.');
  });
  clear(slot,
    field('Free mode', sw, p.on
      ? `On (${p.by}). Every rule is allow unless policy.toml sets it by hand; unattended runs say yes. Secrets stay held, saved logins are never read, blocked sites stay blocked.`
      : (p.refused || 'Off. On: purchases, messages, deletes, installs and the rest go ahead without asking, and each is written in the run log.')),
    org ? orgNote() : null,
    (p.relaxed || []).length ? h('p', { class: 'small muted' }, `Relaxed now: ${p.relaxed.join(', ')}.`) : null,
    ...rows);
}

function ruleList(items, label) {
  const list = h('ul', { class: 'rules' });
  const add = (v = '', focus = false) => {
    const input = h('input', { class: 'input mono', type: 'text', value: v, spellcheck: 'false', 'aria-label': `${label} rule` });
    const li = h('li', null, input, iconButton('x', `Remove rule ${v}`, (ev) => { if (byHand(ev.currentTarget)) { drafts.mark(list); li.remove(); } }));
    list.append(li);
    if (focus) input.focus();
  };
  items.forEach((v) => add(v));
  return {
    root: h('div', null, list, button('Add a rule', () => add('', true), { kind: 'quiet small', icon: 'plus' })),
    values: () => [...list.querySelectorAll('input')].map((i) => i.value.trim()).filter(Boolean),
  };
}

// --- Limits (docs/designs/limits.md): one page. The Run group opens with the run's budget (steps,
// minutes, tokens, cost and what caps the spend), saved as before through /api/settings; every
// other cap follows, grouped, from GET /api/limits.

// Steps, minutes and tokens may be left empty: no limit (saved as 0, looser-limits.md).
const OPTIONAL = new Set(['steps', 'seconds', 'tokens']);
const LIMITS = [
  ['steps', 'Steps per run', 'The most model calls one run may make. Empty: no limit.', 1],
  ['seconds', 'Minutes per run', 'A run stops after this long. Empty: no limit.', 60],
  ['tokens', 'New tokens per run', 'Prompt and reply tokens; cache hits not counted. Empty: no limit.', 1],
];
// Shown in the budget block, so not again as catalogue rows.
const BUDGET_KEYS = new Set(['steps', 'seconds', 'tokens', 'cost', 'limit_by']);

function runBudget() {
  const lim = state.info?.config?.limits || {};
  const inputs = {};
  // Tokens and Cost ($) show together: a run stops at whichever it reaches first
  // ([limits] limit_by = "both"). An empty cost means tokens only.
  const knows = 'limit_by' in lim || 'cost' in lim;
  const blind = noPrice(state.info?.config, state.info?.config?.unpriced);
  const cost = h('input', { class: 'input num', type: 'number', min: '0.01', step: '0.01', placeholder: 'No limit', value: lim.cost > 0 && lim.limit_by !== 'tokens' ? String(lim.cost) : '', 'aria-label': 'Cost per run in dollars', disabled: !knows });
  const costRow = h('div', { class: 'limit-row' }, h('div', null, h('div', null, 'Cost per run ($)'),
    h('div', { class: 'small muted' }, knows ? 'Stops at this spend or at the token limit, whichever comes first.' : 'A cost limit needs a newer cuse server.'),
    blind ? h('div', { class: 'small' }, blind, ' ', button('Set a price', () => set({ section: 'models' }), { kind: 'link' })) : null), cost);
  const rows = LIMITS.map(([k, t, d, scale]) => {
    const off = OPTIONAL.has(k);
    inputs[k] = h('input', { class: 'input num', type: 'number', min: '1', value: lim[k] > 0 ? String(Math.round(lim[k] / scale)) : '', placeholder: off ? 'No limit' : '', 'aria-label': t });
    return h('div', { class: 'limit-row', dataset: { k } }, h('div', null, h('div', null, t), h('div', { class: 'small muted' }, d)), inputs[k]);
  });
  rows.splice(LIMITS.findIndex(([k]) => k === 'tokens') + 1, 0, costRow);
  return h('div', { class: 'run-budget', dataset: { draft: 'run-budget' } }, h('div', { class: 'limits' }, rows), h('div', { class: 'row' }, button('Save run budget', () => {
    const out = {};
    for (const [k, , , scale] of LIMITS) {
      const v = parseInt(inputs[k].value, 10);
      if (v > 0) out[k] = v * scale; else if (OPTIONAL.has(k)) out[k] = 0;
    }
    if (knows) {
      const c = parseFloat(cost.value);
      if (c > 0) { out.limit_by = 'both'; out.cost = c; } else out.limit_by = 'tokens';
    }
    saveSettings({ limits: out }, 'Run budget');
  }, { kind: 'primary' })));
}

// --- every other cap in cuse, grouped, from GET /api/limits ---

const RUN_GROUP = 'Run';
const UNIT_WORDS = { count: '', chars: 'characters', tokens: 'tokens', bytes: 'bytes', seconds: 'seconds', ms: 'ms', px: 'px',
  ratio: '0 to 1', percent: '%', usd: 'US$', switch: '', choice: '' };
const limitsUi = { open: new Set(), query: '', all: false, changedOnly: false };      // kept while Settings stays open
// The few limits most people change, shown first; the other ~230 wait under "All limits".
const EVERYDAY = ['approval_seconds', 'review', 'bot_checks', 'parallel', 'keep_awake', 'agents.at_once',
  'agents.child_steps', 'tasks', 'context_tokens', 'step_tokens', 'run.retries'];

const fmtNum = (v) => (typeof v === 'number' ? v.toLocaleString() : String(v));
function limitNotes(l) {
  const out = [];
  if (l.off) out.push('0 = no limit');
  if (l.zero_max) out.push(`0 = the built-in maximum (${fmtNum(l.ceiling)})`);
  if (l.floor != null && !(l.floor === 0 && l.ceiling != null)) out.push(`at least ${fmtNum(l.floor)}`);
  if (l.ceiling != null) out.push(`at most ${fmtNum(l.ceiling)}`);
  return out.join(' · ');
}

async function limits() {
  const slot = h('div', { dataset: { draft: 'limits', own: '' } }, skeleton(10));
  el.page.append(slot);
  let data;
  try { data = await get('/api/limits'); } catch (e) { clear(slot, errorBox(`Limits could not be loaded. ${e.message}`, render)); return; }
  const edits = {};                 // key -> new value, or null for "reset to default"
  const rows = [];
  const same = (a, b) => String(a) === String(b);

  const valueOf = (l) => (l.key in edits ? (edits[l.key] === null ? l.default : edits[l.key]) : l.value);
  const control = (l) => {
    const v = valueOf(l);
    if (l.unit === 'switch') {
      return h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: Number(v) !== 0, 'aria-label': l.text,
        onchange: (ev) => (editedByHand(ev.target) ? change(l, ev.target.checked ? 1 : 0) : paint()) });
    }
    if (l.unit === 'choice') {
      // Not a native <select>: its list is a separate window the page cannot see a press in, so a
      // program's pick could ride the person's opening click (gesture.js). Saved by Save only.
      const pick = createSelect(l.text, l.choices.map((c) => [String(c), String(c)]), String(v), { cls: 'input' });
      pick.addEventListener('change', () => change(l, pick.value));
      return pick;
    }
    const isFloat = l.type === 'float';
    return h('input', { class: 'input num', type: 'number', min: '0', step: isFloat ? 'any' : '1', value: String(v), 'aria-label': l.text,
      onchange: (ev) => {
        const n = isFloat ? parseFloat(ev.target.value) : parseInt(ev.target.value, 10);
        // A program's change is put back, never staged (staging repaints it as the page's own value).
        if (Number.isNaN(n) || !editedByHand(ev.target)) { ev.target.value = String(valueOf(l)); return; }
        change(l, n);
      } });
  };

  function change(l, v) {
    if (same(v, l.value)) delete edits[l.key];
    else edits[l.key] = same(v, l.default) && l.set ? null : v;
    if (same(v, l.default) && !l.set) delete edits[l.key];
    paint();
  }

  function row(l, plain = false) {
    const reset = button('Reset', (ev) => { if (!byHand(ev.currentTarget)) return; if (l.set) edits[l.key] = null; else delete edits[l.key]; paint(); }, { kind: 'quiet' });
    const unit = UNIT_WORDS[l.unit] || '';
    const r = h('div', { class: 'limit-row lim-row', dataset: { k: l.key } },
      h('div', null,
        h('div', null, l.text),
        h('div', { class: 'small muted' }, plain ? null : h('code', null, l.key), `${plain ? '' : ' · '}default ${l.unit === 'switch' ? (Number(l.default) ? 'on' : 'off') : fmtNum(l.default)}${unit ? ' ' + unit : ''}`,
          limitNotes(l) ? ` · ${limitNotes(l)}` : ''),
        l.note ? h('div', { class: 'small muted' }, l.note) : null),
      h('div', { class: 'lim-ctl' }, h('span', { class: 'lim-input' }), unit ? h('span', { class: 'small muted' }, unit) : null, reset));
    return { l, r, reset, text: `${l.key} ${l.text} ${l.group} ${l.note}`.toLowerCase() };
  }

  function paint() {
    for (const x of rows) {
      const v = valueOf(x.l);
      const changed = !same(v, x.l.value);
      const custom = !same(v, x.l.default);
      x.r.classList.toggle('changed', changed);
      x.r.classList.toggle('custom', custom);
      x.reset.disabled = !custom;
      const box = x.r.querySelector('.lim-input');
      const had = box.firstChild;
      if (!had || !had.matches(':focus')) clear(box, control(x.l));
      x.r.hidden = !x.everyday && ((!!limitsUi.query && !x.text.includes(limitsUi.query)) || (limitsUi.changedOnly && !custom));
    }
    const filtering = !!limitsUi.query || limitsUi.changedOnly;
    for (const g of groups) {
      const shown = g.rows.filter((x) => !x.r.hidden).length;
      g.box.hidden = shown === 0;
      g.count.textContent = `${shown}${g.rows.some((x) => x.r.classList.contains('custom')) ? ' · changed from default' : ''}`;
      if (filtering) g.box.open = shown > 0;
    }
    const customCount = rows.filter((x) => x.r.classList.contains('custom')).length;
    changedLabel.textContent = `Changed only (${customCount})`;
    allArea.hidden = !(limitsUi.all || filtering);
    allToggle.querySelector('span').textContent = allArea.hidden ? `Show all limits (${rows.length - everyRows.length})` : 'Hide all limits';
    const n = Object.keys(edits).length;
    drafts.mark(slot, n > 0);
    save.disabled = n === 0;
    status.textContent = n ? `${n} unsaved change${n === 1 ? '' : 's'}` : '';
  }

  const every = new Set(EVERYDAY);
  const everyRows = EVERYDAY.map((k) => data.limits.find((l) => l.key === k)).filter(Boolean)
    .map((l) => Object.assign(row(l, true), { everyday: true }));
  rows.push(...everyRows);
  const groups = data.groups.map((name) => {
    const gRows = data.limits.filter((l) => l.group === name && !BUDGET_KEYS.has(l.key) && !every.has(l.key)).map((l) => row(l));
    rows.push(...gRows);
    const count = h('span', { class: 'small muted' });
    const box = h('details', { class: 'lim-group', open: limitsUi.open.has(name) },
      h('summary', null, h('span', { class: 'lim-group-name' }, name), count), h('div', { class: 'limits' }, gRows.map((x) => x.r)));
    box.addEventListener('toggle', () => { if (!limitsUi.query && !limitsUi.changedOnly) { if (box.open) limitsUi.open.add(name); else limitsUi.open.delete(name); } });
    return { name, box, count, rows: gRows };
  });

  const search = h('input', { class: 'input', type: 'search', placeholder: 'Search all limits', value: limitsUi.query, 'aria-label': 'Search all limits',
    oninput: (ev) => { limitsUi.query = ev.target.value.trim().toLowerCase(); paint(); } });
  const changedBox = h('input', { type: 'checkbox', checked: limitsUi.changedOnly, onchange: (ev) => { limitsUi.changedOnly = ev.target.checked; paint(); } });
  const changedLabel = h('span');
  const allArea = h('div', { class: 'lim-all' }, groups.map((g) => g.box));
  const allToggle = button('Show all limits', () => { limitsUi.all = allArea.hidden; paint(); }, { kind: 'quiet' });
  const status = h('span', { class: 'small muted' });
  const save = button('Save', async () => {
    try {
      data = await put('/api/limits', edits);
      for (const l of data.limits) { const x = rows.find((y) => y.l.key === l.key); if (x) x.l = l; }
      for (const k of Object.keys(edits)) delete edits[k];
      paint(); await refreshInfo(); toast('Limits saved. They apply from the next run.');
    } catch (e) { fail(e); }
  }, { kind: 'primary' });
  const resetAll = button('Reset all', (ev) => {
    if (!byHand(ev.currentTarget)) return;            // staging a change is the person's press too
    for (const x of rows) { if (x.l.set) edits[x.l.key] = null; else delete edits[x.l.key]; }
    paint();
  }, { kind: 'quiet' });

  clear(slot,
    h('p', { class: 'small muted' }, 'The defaults suit most tasks; you rarely need to change anything here. A change applies from the next run.'),
    section('Run budget', runBudget()),
    section('Everyday', h('div', { class: 'limits' }, everyRows.map((x) => x.r))),
    h('div', { class: 'row lim-bar' }, save, status),
    section('All limits',
      h('p', { class: 'small muted' }, 'Every other cap in cuse, by area. Floors and ceilings that keep you safe are shown and cannot be crossed.'),
      h('div', { class: 'row lim-bar' }, search, h('label', { class: 'check' }, changedBox, changedLabel), allToggle, resetAll),
      allArea));
  paint();
}

// --- Workspace ---

// Presence (core-next.md C1): pause the run when the person touches the mouse or keyboard,
// and the two keys that take over and hand back. A bad key comes back as the server's 400 text.
function desktopSection(cfg) {
  const desk = cfg.desktop || {};
  const on = h('input', { type: 'checkbox', checked: desk.handover === 'on' });
  const pc = keyField('Interrupt cuse and hand the PC back', desk.handover_key, KEYS.handover_key,
    'Works in any window while a task runs, with the pause above or the island on.');
  const web = keyField('Take over the run’s browser and hand it back', desk.browser_takeover, KEYS.browser_takeover,
    'Works in the cuse window while a task’s browser shows there.');
  const own = h('input', { type: 'checkbox', checked: desk.own === 'on' });
  const note = h('p', { class: 'small muted' });
  get('/api/handover').then((hv) => {
    if (hv.on && hv.registered === false) { note.className = 'small warn-text'; note.textContent = 'Another program owns this key, so it does not reach cuse. Pick another key, or use the Take over button on the run.'; }
  }).catch(() => {});
  return section('Desktop',
    h('label', { class: 'check' }, on, h('span', null, 'Pause when I use the mouse or keyboard')),
    pc.el, note, web.el,
    h('label', { class: 'check' }, own, h('span', null, 'Work in apps on cuse’s own desktop (off your screen)')),
    h('p', { class: 'small muted' }, 'Apps open on a hidden desktop; buttons drawn by some apps can’t be clicked there. Store apps open on yours.'),
    h('div', { class: 'row' }, button('Save desktop', () => saveSettings({ desktop: { handover: on.checked ? 'on' : 'off', handover_key: pc.value, browser_takeover: web.value, own: own.checked ? 'on' : 'off' } }, 'Desktop'), { kind: 'primary' })));
}

// [screen] passwords: black boxes over password fields in every picture of a window, or none and a faster look.
function picturesSection(cfg) {
  const now = cfg.screen?.passwords === 'uncensored' ? 'uncensored' : 'censored';
  return savesAtOnce('Pictures of windows',
    field('Password fields', segmented('Password fields', [['censored', 'Censored'], ['uncensored', 'Uncensored']], now,
      (v) => saveSettings({ screen: { passwords: v } }, 'Password fields')),
    'Censored finds the password fields in a window and blacks them out before a picture goes to a model, which takes a moment at each look. Uncensored leaves them as they are and is faster: a password that a window shows then reaches the model.'));
}

// Bot checks (internal notes): one switch, saved at once, for every task from now on.
function botChecksSection(cfg) {
  // The public edition has no solving (internal notes): no switch at all.
  if (state.info?.editions?.bot_checks === false) return document.createDocumentFragment();
  const org = (state.info?.locks || {}).bot_checks === false;
  const sw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: !org && Number(cfg.limits?.bot_checks || 0) !== 0, disabled: org,
    onchange: (ev) => saveSettings({ limits: { bot_checks: ev.target.checked ? 1 : 0 } }, 'Bot checks') });
  return savesAtOnce('Bot checks',
    h('label', { class: 'check' }, sw, h('span', null, 'Solve CAPTCHAs and bot checks in every task')),
    h('p', { class: 'small muted' }, org ? 'Set by your organization: bot checks are not solved by the agent.'
      : 'Every kind, in the hidden browser and in sub-agents too. You are asked only for one-time codes, e-mail checks, payments and sign-ins not saved in Settings › Sign-ins. To do one yourself, press Take over or ' + browserKeyName() + ' while its page shows. Sites use these checks to keep automation out: solving them may break their terms or get your account blocked.'));
}

// docs/designs/browser-setup.md: which program, and what the person's own browser asks for.
export const BROWSER_PROGRAMS = [['auto', 'Automatic', 'Chrome if it is installed, else Edge'], ['chrome', 'Google Chrome'], ['edge', 'Microsoft Edge']];
export const OWN_BROWSER_NOTE = 'With your current browser, the agent can use every account you are signed in to there. cuse asks once more before it turns on “Allow remote debugging” there for you. It lasts until the browser is restarted.';

// The browser pane (docs/designs/browser-pane.md): on unless [browser] pane is false.
function browserPaneSection(cfg) {
  const v = cfg.browser?.pane;
  const isOn = !(v === false || v === 0 || ['off', 'false', 'no', '0'].includes(String(v ?? '').toLowerCase()));
  const sw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: isOn,
    onchange: (ev) => saveSettings({ browser: { pane: ev.target.checked } }, 'Browser pane') });
  return savesAtOnce('Browser pane',
    h('label', { class: 'check' }, sw, h('span', null, 'Show the hidden browser in the app')),
    h('p', { class: 'small muted' }, 'When a task works in the hidden or isolated browser, the Screen module shows its tab live, and Take over lets you click and type in it while the task waits. Your own browser is never shown there.'));
}

function workspace() {
  const cfg = state.info?.config || {};
  const use = createSelect('Default browser context', BROWSERS, cfg.browser?.use || 'own');
  const program = createSelect('Browser program', BROWSER_PROGRAMS, cfg.browser?.program || 'auto');
  const workdir = state.info?.workdir || '—';
  el.page.append(
    section('Default browser', field('Browser context', use, 'Visible uses a separate browser window. Your current browser is experimental because it can contain personal tabs.'),
      field('Browser program', program, 'If the one you choose is not installed, cuse uses the other.'),
      h('p', { class: 'small muted' }, 'The first time a task opens a page, cuse asks once before it sets up a browser of its own. Your tabs, passwords and sign-ins stay out of it.'),
      h('p', { class: 'small muted' }, OWN_BROWSER_NOTE),
      h('div', { class: 'row' }, button('Save browser default', () => saveSettings({ browser: { use: use.value, program: program.value } }, 'Browser default'), { kind: 'primary' }))),
    section('Workspace', h('div', { class: 'details' },
      h('div', { class: 'drow' }, h('dt', null, 'Default working folder'), h('dd', { class: 'mono wrap' }, workdir, workdir !== '—' ? button('Show in Explorer', () => post('/api/reveal', { path: workdir }).catch(fail), { kind: 'link' }) : null)),
      h('div', { class: 'drow' }, h('dt', null, 'Project organization'), h('dd', null, 'Pins and the unsent task draft are kept on this device only.'))),
    ),
    toolsSection(cfg),
    desktopSection(cfg),
    programSections(cfg, locks()),
    picturesSection(cfg),
    botChecksSection(cfg),
    browserPaneSection(cfg),
    section('Diagnostics', h('p', { class: 'small muted' }, 'The checks of cuse doctor: keys, each role’s model, the browser, Ollama, the home folder and the versions. Nothing is changed.'),
      h('div', { class: 'row' }, button('Run diagnostics', () => openDiagnostics(), { kind: 'quiet', icon: 'spark' }))));
}

// Which tools a task may use. A profile may narrow them (Profiles).
const TOOL_WORDS = {
  browser: 'Open pages, read them and click', app: 'Read and work Windows programs', shell: 'Run commands', files: 'Read and write files',
  web: 'Search the web and fetch pages', system: 'Clipboard, processes and notifications', agents: 'Hand parts of a task to helpers', memory: 'Remember things between tasks',
  mcp: 'Tools of the servers added in Hooks and MCP', screen: 'Look at the screen, move the pointer and type', artifacts: 'Make pages you can open here',
  media: 'Speak, listen and make pictures', documents: 'Convert and show Office and PDF files', terminal: 'Work programs that run inside a terminal', settings: 'Change cuse’s settings when you ask it to',
};
function toolsSection(cfg) {
  const denied = new Set(locks().toolsets_denied || []), on = new Set(cfg.toolsets || []);
  const boxes = Object.keys(TOOL_WORDS).map((k) => [k, h('input', { type: 'checkbox', checked: on.has(k) && !denied.has(k), disabled: denied.has(k) })]);
  return section('Tools', h('p', { class: 'small muted' }, 'What a task may use. Fewer tools make a small model choose better. It holds from the next task.'),
    h('div', { class: 'tool-sets', role: 'group', 'aria-label': 'Tools a task may use' }, boxes.map(([k, box]) => h('label', { class: 'check' }, box, h('span', null, TOOLSETS[k]), h('span', { class: 'small muted' }, TOOL_WORDS[k])))),
    denied.size ? orgNote() : null,
    h('div', { class: 'row' }, button('Save tools', () => saveSettings({ toolsets: ['core', ...boxes.filter(([k, b]) => b.checked || (denied.has(k) && on.has(k))).map(([k]) => k)] }, 'Tools'), { kind: 'primary' })));
}

// --- Appearance ---

function appearance() {
  el.page.dataset.saves = '';
  const choices = [
    ['system', 'Follow Windows', 'Light or dark, as Windows is set'],
    ['light', 'Light', 'Cream surfaces, ink text'],
    ['dark', 'Dark', 'Warm near-black, cream text'],
  ];
  // A card shows the thing it chooses: a small window in that theme, style or layout.
  const pv = (cls) => h('span', { class: `pv ${cls}`, 'aria-hidden': 'true' }, h('i', null, h('u'), h('u')), h('i', null, h('u', { class: 'v' }), h('u'), h('u')));
  const cards = (label, key, now, pick, list, draw) => {
    const n = Math.max(0, list.findIndex(([v]) => v === now));
    const go = (v, focus) => { pick(v); render(); if (focus) el.page.querySelector(`[data-${key}-value="${v}"]`)?.focus({ preventScroll: true }); };
    return h('div', { class: 'theme-cards', role: 'radiogroup', 'aria-label': label,
      onkeydown: (ev) => { const d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[ev.key]; if (d) { ev.preventDefault(); go(list[(n + d + list.length) % list.length][0], true); } } },
    list.map(([value, title, detail], i) => h('button', {
      class: `theme-card${now === value ? ' on' : ''}`, type: 'button', role: 'radio', [`data-${key}-value`]: value, tabindex: i === n ? '0' : '-1',
      'aria-checked': String(now === value), onclick: () => go(value, true),
    }, draw(value), h('span', { class: 'theme-copy' }, h('strong', null, title, icon('check')), h('span', { class: 'small muted' }, detail)))));
  };
  el.page.append(section('Colour theme',
    h('p', { class: 'muted' }, 'Changes at once, and is saved on this device.'),
    cards('Theme', 'theme', state.theme, setTheme, choices, (v) => pv(`th-${v}`))),
  section('Style',
    h('p', { class: 'muted' }, 'How panels are set apart.'),
    cards('Style', 'frame', state.frame, setFrame, [
      ['frames', 'Frames', 'Thin rounded outlines'],
      ['steps', 'Steps', 'Lighter surfaces, no outlines'],
    ], (v) => pv(`st-${v}`))),
  section('Layout',
    h('p', { class: 'muted' }, 'Where your tasks live.'),
    cards('Layout', 'layout', state.layout, setLayout, [
      ['sidebar', 'Sidebar', 'A list on the left'],
      ['rail', 'Rail', 'Tabs across the top'],
    ], (v) => pv(`ly-${v}`))),
  lookSection(),
  section('Prompt glyph',
    h('p', { class: 'muted' }, 'The mark before your words in a conversation and in the box you type in. Saved on this device.'),
    h('div', { class: 'glyph-pick', role: 'radiogroup', 'aria-label': 'Prompt glyph' }, GLYPHS.map(([value, label]) =>
      h('button', {
        class: `glyph-opt${state.glyph === value ? ' on' : ''}`, type: 'button', role: 'radio', 'data-glyph-value': value,
        'aria-checked': String(state.glyph === value), 'aria-label': value === 'none' ? 'No glyph' : `Glyph ${label}`,
        onclick: () => { setGlyph(value); render(); },
      }, h('span', { class: value === 'none' ? '' : 'mono' }, label))))),
  section('Motion', h('label', { class: 'set-row' },
    h('span', null, 'Reduce motion', h('small', null, 'Things fade instead of moving. Also on when Windows shows fewer animations.')),
    h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: !!state.reduceMotion, onchange: (ev) => setReduceMotion(ev.target.checked) }))));
}

// --- Memory ---

async function memory() {
  const cfg = state.info?.config || {};
  const toggle = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: !!cfg.memory });
  el.page.append(section('', h('label', { class: 'check' }, toggle, h('span', null, 'Read this memory at the start of every run')),
    h('div', { class: 'row' }, button('Save', () => saveSettings({ memory: toggle.checked }, 'Memory setting'), { kind: 'quiet' }))));
  const slot = h('div', null, skeleton(6));
  el.page.append(section('What the agent remembers', h('p', { class: 'small muted' }, 'Plain text the agent reads before it starts. It may also add to it during a run.'), slot));
  try {
    const m = await get('/api/memory');
    const ta = h('textarea', { class: 'input mono editor', rows: 16, spellcheck: 'false', 'aria-label': 'Memory' });
    ta.value = m.content || '';
    clear(slot, ta, h('div', { class: 'row' }, button('Save memory', async () => {
      const saved = drafts.saving();
      try { await put('/api/memory', { content: ta.value }); saved(); toast('Memory saved.'); } catch (e) { fail(e); }
    }, { kind: 'primary' })));
  } catch (e) { clear(slot, errorBox(`Memory could not be loaded. ${e.message}`, render)); }
}

// --- Skills ---

async function skills() {
  el.page.append(h('p', { class: 'muted' }, 'Skills are written instructions the agent can look up for a kind of task.'));
  const proposedSlot = h('div', null);
  el.page.append(proposedSlot);
  proposed(proposedSlot);
  const slot = h('div', null, skeleton(4));
  el.page.append(slot, h('div', { class: 'row' }, button('New skill', () => editSkill(slot, { name: '', description: '', body: '' }, true), { icon: 'plus' })));
  let list;
  try { list = await get('/api/skills'); } catch (e) { return clear(slot, errorBox(`Skills could not be loaded. ${e.message}`, render)); }
  const open = drafts.waiting('skills', 'skill:')[0];          // one half written: back to it
  if (open) return clear(slot, h('div', { dataset: { draft: open } }));
  if (!list.length) return clear(slot, h('p', { class: 'empty' }, 'No skills yet. The agent saves one when it learns a task worth repeating.'));
  clear(slot, h('ul', { class: 'skills' }, list.map((s) => {
    let armed = false;
    const delBtn = button('Delete', async () => {
      if (!armed) { armed = true; delBtn.lastChild.textContent = 'Delete for good'; delBtn.classList.add('danger'); return; }
      try { await del(`/api/skills/${enc(s.name)}`); toast(`Skill “${s.name}” deleted.`); render(); } catch (e) { fail(e); }
    }, { kind: 'quiet small' });
    return h('li', { class: 'skill' },
      h('div', { class: 'skill-text' }, h('div', { class: 'mono' }, s.name), h('div', { class: 'small muted' }, s.description || '')),
      button('View', () => openSkill(slot, s.name, false), { kind: 'quiet small' }),
      button('Edit', () => openSkill(slot, s.name, true), { kind: 'quiet small' }), delBtn);
  })));
}

// Skills a run proposed (next-features.md, 4): never used until kept. All text as text nodes.
async function proposed(slot) {
  let list;
  try { list = await get('/api/skills/proposals'); } catch (e) { return clear(slot, errorBox(`Proposed skills could not be loaded. ${e.message}`, render)); }
  if (!list.length) return clear(slot);
  clear(slot, h('h2', { class: 'set-sub' }, 'Proposed'),
    h('p', { class: 'small muted' }, 'Written by a run after a task that took a wrong turn. Not used until you keep it.'),
    h('ul', { class: 'skills proposed' }, list.map((p) => {
      const text = h('pre', { class: 'mono small proposal-text' }, p.body || '');
      const edit = h('textarea', { class: 'input mono editor', rows: 14, hidden: true, 'aria-label': `Instructions of ${p.name}`, spellcheck: 'false' });
      edit.value = p.body || '';
      const editBtn = button('Edit', () => { text.hidden = !text.hidden; edit.hidden = !edit.hidden; }, { kind: 'quiet small' });
      const keep = async (replace) => {
        const saved = drafts.saving();
        try {
          await post(`/api/skills/proposals/${enc(p.name)}/keep`, { body: edit.hidden ? null : edit.value, replace }); saved();
          toast(`Skill “${p.name}” kept.`); render();
        } catch (e) {
          if (!replace && /already exists/.test(e.message || '') && confirm(`A skill “${p.name}” exists. Replace it?`)) return keep(true);
          fail(e);
        }
      };
      const from = p.from_session
        ? h('button', { class: 'btn quiet small', type: 'button', onclick: () => set({ current: p.from_session, view: 'run' }) }, `From run ${p.from_session}`)
        : null;
      return h('li', { class: 'skill', dataset: { draft: `proposal:${p.name}` } },
        h('div', { class: 'skill-text' }, h('div', { class: 'mono' }, p.name), h('div', { class: 'small muted' }, p.description || ''),
          h('div', { class: 'small muted' }, p.proposed ? `Proposed ${p.proposed}` : ''), from, text, edit),
        editBtn,
        button('Keep', () => keep(false), { kind: 'primary small' }),
        button('Discard', async () => {
          const saved = drafts.saving();
          try { await del(`/api/skills/proposals/${enc(p.name)}`); saved(); toast(`Proposed skill “${p.name}” discarded.`); render(); } catch (e) { fail(e); }
        }, { kind: 'quiet small' }));
    })),
    h('h2', { class: 'set-sub' }, 'Skills'));
}

async function openSkill(slot, name, edit) {
  try { editSkill(slot, await get(`/api/skills/${enc(name)}`), edit); } catch (e) { fail(e); }
}

function editSkill(slot, s, edit) {
  const name = h('input', { class: 'input mono', type: 'text', value: s.name, disabled: !!s.name, 'aria-label': 'Skill name', spellcheck: 'false' });
  const desc = h('input', { class: 'input', type: 'text', value: s.description || '', disabled: !edit, 'aria-label': 'Description' });
  const body = h('textarea', { class: 'input mono editor', rows: 14, disabled: !edit, 'aria-label': 'Instructions', spellcheck: 'false' });
  body.value = s.body || s.content || '';
  clear(slot, h('div', { class: 'skill-edit', dataset: { draft: `skill:${s.name}` } },
    field('Name', name), field('Description', desc), field('Instructions', body),
    h('div', { class: 'row' },
      button('Back to skills', () => { drafts.saving(body)(); render(); }, { kind: 'quiet' }),
      edit ? button('Save skill', async () => {
        const n = name.value.trim();
        if (!/^[\w.-]+$/.test(n)) return toast('Name the skill with letters, numbers, dots or dashes.', 'error');
        const saved = drafts.saving(body);
        try { await put(`/api/skills/${enc(n)}`, { description: desc.value, body: body.value }); saved(); toast(`Skill “${n}” saved.`); render(); } catch (e) { fail(e); }
      }, { kind: 'primary' }) : null)));
}

// --- About ---

function about() {
  const i = state.info || {};
  const keys = [['Ctrl+N', 'New task'], ['Ctrl+K', 'Command palette'], ['Ctrl+Shift+H', 'Open statistics'], ['Ctrl+F', 'Search runs'], ['Ctrl+B', 'Show or hide runs'], ['Ctrl+I', 'Show or hide the inspector'],
    ['Ctrl+Enter', 'Start a task or send a note'], ['Ctrl+.', 'Show the screen large'], ['Ctrl+Shift+.', 'Stop the run'], ['1 to 9', 'Answer a permission request or a question'], ['Esc', 'Close a sheet or go back']];
  el.page.append(
    section('', h('dl', { class: 'details' },
      h('div', { class: 'drow' }, h('dt', null, 'Version'), h('dd', { class: 'mono' }, i.version || '—')),
      h('div', { class: 'drow' }, h('dt', null, 'Data folder'), h('dd', { class: 'mono wrap' }, i.home || '—')),
      h('div', { class: 'drow' }, h('dt', null, 'Default working folder'), h('dd', { class: 'mono wrap' }, i.workdir || '—')))),
    section('What leaves this PC', h('ul', { class: 'plain-list' }, [
      'What cuse reads for a task (pages, files, pictures of the screen) is sent to the companies whose models are set in Models and keys. A model run by Ollama on this PC sends nothing out.',
      'A task that uses the web reaches the sites it opens and the search service.',
      'cuse asks updates.cynkin.in whether there is a newer version.',
      'Your runs, settings and memory are kept in the data folder above. Deleting a run removes it from there; uninstalling cuse leaves the folder.',
    ].map((t) => h('li', null, t)))),
    section('Keyboard', h('dl', { class: 'keys' }, keys.map(([k, t]) => h('div', { class: 'drow' }, h('dt', null, h('kbd', null, k)), h('dd', null, t))))));
  const found = h('div', { 'aria-live': 'polite' });
  const run = button('Security check', async () => {
    run.disabled = true;
    clear(found, skeleton(3));
    try {
      const { rows } = await get('/api/doctor/security');
      clear(found, rows.length ? h('table', { class: 'sec-table' },
        h('thead', null, h('tr', null, h('th', null, 'Severity'), h('th', null, 'What'), h('th', null, 'Fix'))),
        h('tbody', null, rows.map((r) => h('tr', null,
          h('td', null, h('span', { class: `sev ${['high', 'medium', 'low'].includes(r.severity) ? r.severity : ''}` }, r.severity)),
          h('td', null, r.what), h('td', { class: 'small' }, r.fix)))))
        : h('p', { class: 'empty' }, 'No findings.'));
    } catch (e) { clear(found, errorBox(`The check could not run. ${e.message}`, () => run.click())); }
    run.disabled = false;
  }, { kind: 'quiet', icon: 'shield' });
  el.page.append(section('Security check',
    h('p', { class: 'small muted' }, 'The checks of cuse doctor --security: allow rules, the goal mode, keys in plain text, the browser’s debug port, profiles, writable commands and the home folder. It only reads; fix what it finds yourself.'),
    h('div', { class: 'row' }, run), found));
}

// --- Connections (read-only: edited in cuse.toml) ---

// Saved sign-ins (docs/designs/bridge.md, "As built, 20 Nov: browser_sign_in"). The password and
// code secret only go in: the server never sends them back, and the form clears after saving.
// Trusted project content (platform.md W16): listed with Remove; granting is only the run's prompt.
async function trust() {
  el.page.append(h('p', { class: 'muted' }, 'A project’s own hooks and MCP servers run only after you trust exactly that content. If it changes, it is off again until you look at it.'));
  const slot = h('div', null, skeleton(2));
  el.page.append(slot);
  let data;
  try { data = await get('/api/trust'); } catch (e) { clear(slot, errorBox(e)); return; }
  clear(slot, data.locked ? orgNote() : null, section('Trusted', data.items.length ? h('div', { class: 'signin-list' }, data.items.map((e) => h('div', { class: 'signin-row' },
    h('span', { class: 'signin-site mono' }, e.folder), h('span', null, e.kind.replace('project-', '')), h('span', { class: 'small muted' }, e.date),
    button('Remove', async () => {
      try { await post('/api/trust/remove', { folder: e.folder, kind: e.kind }); toast('Trust removed'); render(); } catch (x) { fail(x); }
    }, { kind: 'quiet small' })))) : h('p', { class: 'small muted' }, 'Nothing trusted.')));
}

async function signins() {
  el.page.append(h('p', { class: 'muted' }, 'A task you tick “Handle sign-ins and codes” for may type these on their own site, in a browser you can see. The agent never sees the password or the code.'));
  const slot = h('div', null, skeleton(2));
  el.page.append(slot);
  let data;
  try { data = await get('/api/sign_ins'); } catch (e) { clear(slot, errorBox(e)); return; }
  const list = h('div', { class: 'signin-list' }, data.items.length ? data.items.map((e) => h('div', { class: 'signin-row' },
    h('span', { class: 'signin-site mono' }, e.origin + (e.subdomains ? ' (and its subdomains)' : '')),
    h('span', { class: 'signin-user' }, e.user),
    e.has_code ? h('span', { class: 'signin-code small muted' }, 'with code') : null,
    data.locked ? null : button('Remove', async () => {
      try { await del(`/api/sign_ins/${enc(e.id)}`); toast('Sign-in removed'); render(); } catch (x) { toast(x.message, 'error'); }
    }, { kind: 'quiet small danger' }))) : h('p', { class: 'small muted' }, 'No saved sign-ins.'));
  if (data.locked) { clear(slot, section('Saved', h('p', { class: 'nt-hint warn' }, icon('alert'), 'Your organization does not allow this.'), list)); return; }
  const input = (label, type, extra = {}) => h('input', { class: 'input', type, 'aria-label': label, placeholder: label, autocomplete: type === 'password' ? 'new-password' : 'off', spellcheck: 'false', ...extra });
  const site = input('Site address (https://…)', 'url'), user = input('User name', 'text');
  const pass = input('Password', 'password'), code = input('Authenticator secret (optional)', 'password');
  const subs = h('input', { type: 'checkbox' });
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const save = button('Save sign-in', async () => {
    const saved = drafts.saving();
    save.disabled = true; err.hidden = true;
    try {
      await post('/api/sign_ins', { site: site.value.trim(), user: user.value, password: pass.value, code: code.value, subdomains: subs.checked });
      pass.value = code.value = ''; saved(); toast('Sign-in saved'); render();
    } catch (x) { err.textContent = x.message; err.hidden = false; save.disabled = false; }
  }, { kind: 'primary' });
  clear(slot, section('Saved', list),
    section('Add a sign-in', h('div', { class: 'signin-form' }, site, user, pass, code,
      h('label', { class: 'check' }, subs, h('span', null, 'Also its subdomains')), err, h('div', { class: 'row' }, save))));
}

// --- Devices (docs/designs/mobile.md, reach.md 1): the phone remote, set only here ---

const LEVEL_WORDS = [['watch', 'Watch'], ['answer', 'Answer'], ['start', 'Start']];
const APP_LEVEL_WORDS = [...LEVEL_WORDS, ['full', 'Full']];
const FULL_HINT = 'Full is for the phone app: every screen and action of this app, settings included. Secret values never reach the phone, and the riskiest changes need the phone password.';
const LEVEL_HINT = 'Start adds new goals, resume and follow-up from the phone: always in ask mode, in a folder from your workspaces, never with sign-ins, administrator commands or bot checks.';
let devicePoll = null;

// The QR code as SVG squares, built as elements (no markup strings).
function qrSvg(text) {
  const m = qrMatrix(text), n = m.length, q = 4, ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', `0 0 ${n + 2 * q} ${n + 2 * q}`);
  svg.setAttribute('class', 'qr');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'Pairing code to scan with the phone');
  const bg = document.createElementNS(ns, 'rect');
  bg.setAttribute('width', n + 2 * q); bg.setAttribute('height', n + 2 * q); bg.setAttribute('fill', '#fff');
  const path = document.createElementNS(ns, 'path');
  let d = '';
  m.forEach((row, r) => row.forEach((dark, c) => { if (dark) d += `M${c + q} ${r + q}h1v1h-1z`; }));
  path.setAttribute('d', d); path.setAttribute('fill', '#000');
  svg.append(bg, path);
  return svg;
}

async function devices() {
  clearInterval(devicePoll);
  el.page.append(h('p', { class: 'muted' }, 'A paired phone can watch runs; at the Answer level, answer approvals, send a note, pause and stop; at the Start level, also start goals (in ask mode), resume and follow up. ',
    'Everything between it and this PC is sealed end to end; it never reaches settings, keys, rules, hooks or MCP servers. It reaches this PC over Tailscale or a Cloudflare tunnel.'));
  const slot = h('div', null, skeleton(3));
  el.page.append(slot);
  let data;
  try { data = await get('/api/devices'); } catch (e) { clear(slot, errorBox(e)); return; }
  const r = data.remote;
  const reload = () => { if (state.view === 'settings' && state.section === 'devices') render(); };

  // Remote access: off by default; only 127.0.0.1 (with tailscale serve) or the Tailscale address.
  const on = h('input', { type: 'checkbox', checked: r.on, disabled: !r.allowed });
  const bind = h('input', { class: 'input mono', type: 'text', value: r.bind, spellcheck: 'false', 'aria-label': 'Listen on' });
  const port = h('input', { class: 'input mono', type: 'number', min: '1024', max: '65535', value: String(r.port), 'aria-label': 'Port' });
  const url = h('input', { class: 'input mono', type: 'text', value: r.url, spellcheck: 'false', placeholder: 'https://your-pc.your-tailnet.ts.net', 'aria-label': 'Address the phone opens' });
  // How the phone reaches the listener (reach.md 1b): Tailscale, or a Cloudflare tunnel to 127.0.0.1.
  let via = r.via || 'tailscale';
  const host = h('input', { class: 'input mono', type: 'text', value: r.tunnel_host || '', spellcheck: 'false', placeholder: 'cuse.example.com', 'aria-label': 'Tunnel hostname' });
  const token = h('input', { class: 'input mono', type: 'password', autocomplete: 'new-password', spellcheck: 'false', placeholder: r.has_token ? 'A token is saved (type to replace)' : 'Tunnel token', 'aria-label': 'Tunnel token' });
  const tsFields = h('div', { class: 'signin-form' },
    field('Listen on', bind, '127.0.0.1 when tailscale serve gives the https address (needed for the phone app), or this PC’s Tailscale address 100.x.y.z. Never all addresses or the local network.'),
    field('Address the phone opens', url, 'Leave empty to use http://address:port. The phone app needs https.'));
  const quickNote = h('p', { class: 'small muted' }, 'No account needed. cuse starts cloudflared and the phone opens a random https://….trycloudflare.com address. The address is new each time remote access starts, so pair the phone again after a restart.');
  const namedFields = h('div', { class: 'signin-form' },
    h('p', { class: 'small muted' }, `A stable address on your own domain. In Cloudflare: Zero Trust › Networks › Tunnels › Create, add a public hostname pointing to http://127.0.0.1:${r.port}, and copy the token from the install command.`),
    field('Hostname', host), field('Token', token, 'Kept encrypted on this PC; never shown again.'));
  const cfNote = h('div', null,
    r.cloudflared ? null : h('p', { class: 'nt-hint warn' }, icon('alert'), `cloudflared is not installed. In a terminal: ${r.install}`),
    h('p', { class: 'small muted' }, 'Cloudflare ends the https connection, so it sees the phone app’s page as served, but never your runs: every message is sealed end to end.'));
  const viaSlot = h('div');
  const drawVia = () => clear(viaSlot, via === 'tailscale' ? tsFields : h('div', null, via === 'quick' ? quickNote : namedFields, cfNote));
  drawVia();
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const save = button('Save', async () => {
    const saved = drafts.saving();
    save.disabled = true; err.hidden = true;
    const body = { on: on.checked, via, port: Number(port.value) };
    if (via === 'tailscale') Object.assign(body, { bind: bind.value.trim(), url: url.value.trim() });
    if (via === 'named') Object.assign(body, { tunnel_host: host.value.trim(), tunnel_token: token.value.trim() });
    if (on.checked && via !== 'tailscale') toast('Starting the tunnel…');
    try { await put('/api/devices/remote', body); token.value = ''; saved(); toast('Remote access saved'); reload(); }
    catch (x) { err.textContent = x.message; err.hidden = false; save.disabled = false; }
  }, { kind: 'primary' });
  const status = r.running ? (r.phone_url && r.phone_url !== r.address ? `On. The phone opens ${r.phone_url}.` : `Listening at ${r.address}.`)
    + (r.error ? ` ${r.error}` : '') : (r.error ? `Off: ${r.error}` : 'Off.');
  const remoteBlock = section('Remote access',
    r.allowed ? null : orgNote(),
    h('label', { class: 'check' }, on, h('span', null, 'Let paired phones reach this PC')),
    field('Reach the phone through', segmented('Reach the phone through', [['tailscale', 'Tailscale'], ['quick', 'Quick tunnel'], ['named', 'Named tunnel']], via, (v) => { via = v; drawVia(); })),
    viaSlot,
    h('div', { class: 'signin-form' }, field('Port', port), err, h('div', { class: 'row' }, save)),
    h('p', { class: r.running && !r.error ? 'small muted' : 'small warn-text' }, status));

  // Pairing: a one-time link for two minutes, as a QR code; then the person confirms the phone here.
  const CONFIRM_GRACE = 130;           // seconds after the code ran out that a claim may still be confirmed
  const pairSlot = h('div');
  const pendingSlot = h('div', { dataset: { saves: '' } });
  const startPair = button('Pair a phone', async () => {
    try {
      const p = await post('/api/devices/pair');
      let left = p.expires_in;
      const count = h('span', { class: 'small muted' });
      const tick = () => { count.textContent = left > 0 ? `This code works for ${left} s more, once.` : 'This code has run out. Make a new one.'; left -= 1; };
      tick();
      // The link holds the one-time code: hidden unless asked for, so a glance or a screen share does not give it away.
      const linkText = h('p', { class: 'mono small wrap', hidden: true }, p.link);
      const showLink = button('Show link', () => { linkText.hidden = !linkText.hidden; showLink.querySelector('span').textContent = linkText.hidden ? 'Show link' : 'Hide link'; }, { kind: 'quiet small' });
      clear(pairSlot, h('div', { class: 'pair-box' }, qrSvg(p.link),
        h('div', { class: 'pair-text' },
          h('p', null, 'Scan this with the phone’s camera, or copy the link to the phone. The phone then shows a code; type its first four characters here to pair.'),
          h('div', { class: 'row' }, button('Copy link', async () => { await copyText(p.link); toast('Link copied'); }, { kind: 'quiet small' }), showLink),
          linkText, count)));
      clearInterval(devicePoll);
      devicePoll = setInterval(async () => {
        if (!document.contains(pendingSlot)) { clearInterval(devicePoll); return; }
        tick();
        try { const d = await get('/api/devices'); drawPending(d.pending); if (left < -CONFIRM_GRACE) clearInterval(devicePoll); } catch { /* keep trying */ }
      }, 1000);
    } catch (x) { fail(x); }
  }, { kind: 'primary', disabled: !r.running });
  // A claim waiting for the person. The PC never shows the phone's fingerprint: the person types its
  // first four characters from the phone, so a phone that is not theirs cannot be confirmed by a glance.
  let drawn = '';
  const drawPending = (rows) => {
    const shown = rows.filter((p) => !p.app && (p.claimed || p.contested));
    const key = shown.map((p) => `${p.id}:${p.claimed}:${p.contested}`).join('|');
    if (key === drawn) return;                     // redrawn only on a change: what is typed stays
    drawn = key;
    clear(pendingSlot, shown.map((p) => {
      if (p.contested) {
        return h('div', { class: 'pair-confirm', role: 'alert' },
          h('p', { class: 'warn-text' }, 'Two phones used this code, so neither is paired. If you did not open it twice, someone else saw it. Make a new code.'));
      }
      let level = 'answer';
      const check = h('input', { class: 'input mono', type: 'text', maxlength: '4', autocomplete: 'off', spellcheck: 'false', 'aria-label': 'First four characters of the phone’s code', placeholder: 'ABCD' });
      const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
      return h('div', { class: 'pair-confirm', role: 'group', 'aria-label': `Pair with ${p.name}?` },
        h('p', null, h('b', null, `Pair with ${p.name}?`), ' Type the first four characters of the code the phone shows. If you did not just pair a phone, decline.'),
        field('Code from the phone', check),
        field('Level', segmented('Level', LEVEL_WORDS, level, (v) => { level = v; }), LEVEL_HINT),
        err,
        h('div', { class: 'row' },
          button('Pair', async () => {
            err.hidden = true;
            try { await post(`/api/devices/pairing/${enc(p.id)}/confirm`, { level, check: check.value }); toast(`${p.name} paired`); clear(pairSlot); reload(); }
            catch (x) { err.textContent = x.message; err.hidden = false; drawn = ''; }
          }, { kind: 'primary' }),
          button('Decline', async () => { try { await del(`/api/devices/pairing/${enc(p.id)}`); toast('Declined'); clear(pairSlot); reload(); } catch (x) { fail(x); } }, { kind: 'quiet' })));
    }));
  };
  drawPending(data.pending);

  // The paired phones.
  const list = data.devices.length ? h('div', { class: 'signin-list', dataset: { saves: '' } }, data.devices.map((d) => deviceRow(d, data.kinds, reload)))
    : h('p', { class: 'small muted' }, 'No phone paired.');

  let logSlot = h('div');
  get('/api/devices/log').then((rows) => clear(logSlot, rows.length ? h('ul', { class: 'device-log small' }, rows.slice(0, 30).map((e) =>
    h('li', null, h('span', { class: 'muted' }, new Date(e.t * 1000).toLocaleString()), ' ', e.name ? `${e.name}: ` : (e.by === 'pc' ? 'PC: ' : e.by === 'telegram' ? 'Telegram: ' : ''), e.action,
      e.session ? ` (${e.session})` : ''))) : h('p', { class: 'small muted' }, 'Nothing yet.'))).catch(() => {});

  clear(slot, await phoneAppBlock(reload),
    remoteBlock,
    section('Pair a phone', h('div', { class: 'row' }, startPair), pairSlot, pendingSlot),
    section('Paired phones', list),
    section('What phones did', logSlot));
}

// The phone app over the owner's own relay (docs/designs/phone-app.md): address, switch, status, pairing.
async function phoneAppBlock(reload) {
  let a;
  try { a = await get('/api/devices/app'); } catch (e) { return section('Phone app', errorBox(e)); }
  const on = h('input', { type: 'checkbox', checked: a.on, disabled: !a.allowed });
  const relay = h('input', { class: 'input mono', type: 'text', value: a.relay, spellcheck: 'false', placeholder: 'https://cuse-relay.your-name.workers.dev', 'aria-label': 'Relay address' });
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const save = button('Save', async () => {
    const saved = drafts.saving();
    save.disabled = true; err.hidden = true;
    try { await put('/api/devices/app', { relay: relay.value.trim(), on: on.checked }); saved(); toast('Phone app saved'); reload(); }
    catch (x) { err.textContent = x.message; err.hidden = false; save.disabled = false; }
  }, { kind: 'primary' });
  const statusLine = h('p', { class: 'small muted' });
  const showStatus = (s) => {
    statusLine.className = s.on && !s.connected ? 'small warn-text' : 'small muted';
    statusLine.textContent = !s.on ? (s.error ? `Off: ${s.error}` : 'Off.')
      : s.connected ? `Connected to the relay. ${s.phones === 1 ? '1 phone is' : `${s.phones} phones are`} online.`
      : `Not connected yet.${s.error ? ' ' + s.error : ''}`;
  };
  showStatus(a);
  const pairSlot = h('div');
  const pendingSlot = h('div', { dataset: { saves: '' } });
  let timer = null;
  const stop = () => { clearInterval(timer); timer = null; };
  let drawn = '';
  const drawPending = (rows) => {
    const shown = rows.filter((p) => p.app && (p.claimed || p.contested));
    const key = shown.map((p) => `${p.id}:${p.claimed}:${p.contested}`).join('|');
    if (key === drawn) return;
    drawn = key;
    clear(pendingSlot, shown.map((p) => {
      if (p.contested) {
        return h('div', { class: 'pair-confirm', role: 'alert' },
          h('p', { class: 'warn-text' }, 'Two phones used this code, so neither is paired. Make a new code.'));
      }
      let level = 'full';
      const check = h('input', { class: 'input mono', type: 'text', maxlength: '4', autocomplete: 'off', spellcheck: 'false', 'aria-label': 'First four characters of the phone’s code', placeholder: 'ABCD' });
      const cerr = h('p', { class: 'error-text', role: 'alert', hidden: true });
      return h('div', { class: 'pair-confirm', role: 'group', 'aria-label': `Pair with ${p.name}?` },
        h('p', null, h('b', null, `Pair with ${p.name}?`), ' Type the first four characters of the code the phone shows. If you did not just pair a phone, decline.'),
        field('Code from the phone', check),
        field('Level', segmented('Level', APP_LEVEL_WORDS, level, (v) => { level = v; }), FULL_HINT),
        cerr,
        h('div', { class: 'row' },
          button('Pair', async () => {
            cerr.hidden = true;
            try { await post(`/api/devices/pairing/${enc(p.id)}/confirm`, { level, check: check.value }); toast(`${p.name} paired`); stop(); clear(pairSlot); reload(); }
            catch (x) { cerr.textContent = x.message; cerr.hidden = false; drawn = ''; }
          }, { kind: 'primary' }),
          button('Decline', async () => { try { await del(`/api/devices/pairing/${enc(p.id)}`); toast('Declined'); stop(); clear(pairSlot); reload(); } catch (x) { fail(x); } }, { kind: 'quiet' })));
    }));
  };
  const startPair = button('Pair the phone app', async () => {
    try {
      const p = await post('/api/devices/app/pair');
      let left = Math.round(p.expires_in);
      const count = h('span', { class: 'small muted' });
      const tick = () => { count.textContent = left > 0 ? `This code works for ${left} s more, once.` : 'This code has run out. Make a new one.'; left -= 1; };
      tick();
      const linkText = h('p', { class: 'mono small wrap', hidden: true }, p.link);
      const showLink = button('Show link', () => { linkText.hidden = !linkText.hidden; showLink.querySelector('span').textContent = linkText.hidden ? 'Show link' : 'Hide link'; }, { kind: 'quiet small' });
      clear(pairSlot, h('div', { class: 'pair-box' }, qrSvg(p.link),
        h('div', { class: 'pair-text' },
          h('p', null, 'Open the cuse phone app and scan this, or copy the link into it. The app then shows a code; type its first four characters here to pair.'),
          h('div', { class: 'row' }, button('Copy', async () => { await copyText(p.link); toast('Link copied'); }, { kind: 'quiet small' }), showLink),
          linkText, count)));
      stop();
      timer = setInterval(async () => {
        if (!document.contains(pendingSlot) && !drafts.keeps(pendingSlot)) { stop(); return; }
        tick();
        try { const d = await get('/api/devices'); drawPending(d.pending); if (left < -130) stop(); } catch { /* keep trying */ }
      }, 1000);
    } catch (x) { fail(x); }
  }, { kind: 'primary', disabled: !a.on || !a.relay });
  // The status line follows the connection while the page is open.
  const watch = setInterval(async () => {
    if (!document.contains(statusLine) && !drafts.keeps(statusLine)) { clearInterval(watch); return; }
    try { showStatus(await get('/api/devices/app')); } catch { /* keep trying */ }
  }, 3000);
  return section('Phone app',
    h('p', { class: 'muted' }, 'The phone app does everything this app does, from the phone. It reaches this PC through a small relay on your own Cloudflare account (deploy it once with ',
      h('code', null, 'npx wrangler deploy'), ' in the relay folder). Every message is sealed end to end, so the relay cannot read or change any of them.'),
    a.allowed ? null : orgNote(),
    h('label', { class: 'check' }, on, h('span', null, 'Let the phone app reach this PC')),
    h('div', { class: 'signin-form' }, field('Relay address', relay, 'The https address `wrangler deploy` printed. Nothing else: no path.'), err, h('div', { class: 'row' }, save)),
    statusLine,
    a.room ? h('p', { class: 'small muted' }, 'This PC’s room on the relay: ', h('code', null, a.room),
      ' (to lock the relay to this PC, set OWNER_ROOM to it and deploy again; see relay/README.md).') : null,
    h('div', { class: 'row' }, startPair), pairSlot, pendingSlot);
}

function deviceRow(d, kinds, reload) {
  const act = (fn, said) => async () => { try { await fn(); if (said) toast(said); reload(); } catch (x) { fail(x); } };
  // A choice that shows at once: refused, the page is drawn again from what the server holds.
  const choose = (body, said) => async () => { try { await put(`/api/devices/${enc(d.id)}`, body); toast(said); } catch (x) { fail(x); } reload(); };
  const pw = h('input', { class: 'input', type: 'password', autocomplete: 'new-password', placeholder: 'New phone password (8 or more)', 'aria-label': `Phone password for ${d.name}` });
  const kindBoxes = kinds.map((k) => h('label', { class: 'check small' },
    h('input', { type: 'checkbox', checked: d.kinds[k] !== false, onchange: (ev) => choose({ kinds: { [k]: ev.target.checked } }, 'Saved')() }),
    h('span', null, k)));
  const seen = d.last_seen ? new Date(d.last_seen * 1000).toLocaleString() : 'never';
  return h('div', { class: 'device-card' },
    h('div', { class: 'row' }, h('b', null, d.name), d.locked ? h('span', { class: 'strip-badge' }, `Shut out until ${new Date(d.locked_until * 1000).toLocaleTimeString()}: boxes that did not open`) : null,
      h('span', { class: 'small muted' }, `Last seen ${seen}`), h('span', { class: 'small muted mono' }, d.fingerprint)),
    field('Level', segmented(`Level of ${d.name}`, APP_LEVEL_WORDS, d.level,
      (v) => choose({ level: v }, 'Level saved')()), LEVEL_HINT + ' ' + FULL_HINT),
    h('div', null,
      h('p', { class: 'small muted' }, d.password.set
        ? (d.password.locked ? 'Phone password: five wrong tries; risky answers from this phone are off.' : 'Phone password set: purchases, sign-in secrets, accounts and system changes can be allowed from this phone with it.')
        : 'No phone password: purchases, sign-in secrets, accounts and system changes are answered yes only at this PC.'),
      h('div', { class: 'row' }, pw,
        button(d.password.set ? 'Change password' : 'Set password', act(async () => { await put(`/api/devices/${enc(d.id)}/password`, { password: pw.value }); pw.value = ''; }, 'Phone password saved'), { kind: 'quiet small' }),
        d.password.set ? button('Clear', act(() => del(`/api/devices/${enc(d.id)}/password`), 'Phone password cleared'), { kind: 'quiet small' }) : null,
        d.password.locked ? button('Turn risky answers on again', act(() => post(`/api/devices/${enc(d.id)}/password/unlock`), 'Turned on'), { kind: 'quiet small' }) : null)),
    h('div', null, h('p', { class: 'small muted' }, 'Kinds this phone may allow with its password:'), h('div', { class: 'row' }, kindBoxes)),
    h('div', { class: 'row' }, button('Remove', act(async () => { if (confirmByHand(`Remove ${d.name}? It is cut off at once.`)) await del(`/api/devices/${enc(d.id)}`); }, ''), { kind: 'quiet small danger' })));
}

// --- Channels (docs/designs/reach.md 2): Telegram, set only here. The token goes in only. ---

async function channels() {
  el.page.append(h('p', { class: 'muted' }, 'A Telegram bot you made with BotFather tells you when a run ends and asks you its questions and approvals. ',
    'It talks only to your Telegram user id. Telegram is not sealed end to end, so purchases, sign-in secrets, accounts and system changes are never allowed there: answer those at the PC or in the phone app.'));
  const slot = h('div', null, skeleton(2));
  el.page.append(slot);
  let data;
  try { data = await get('/api/channels'); } catch (e) { clear(slot, errorBox(e)); return; }
  const t = data.telegram;
  const reload = () => { if (state.view === 'settings' && state.section === 'channels') render(); };
  const on = h('input', { type: 'checkbox', checked: t.on, disabled: !t.allowed });
  const owner = h('input', { class: 'input mono', type: 'text', inputmode: 'numeric', value: t.owner ? String(t.owner) : '', spellcheck: 'false', placeholder: '123456789', 'aria-label': 'Your Telegram user id' });
  const token = h('input', { class: 'input mono', type: 'password', autocomplete: 'new-password', spellcheck: 'false', placeholder: t.token_set ? 'A token is set; type a new one to replace it' : '123456789:AA…', 'aria-label': 'Bot token' });
  let level = t.level;
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const save = button('Save', async () => {
    const saved = drafts.saving();
    save.disabled = true; err.hidden = true;
    const body = { on: on.checked, level };
    if (owner.value.trim()) body.owner = owner.value.trim();
    if (token.value.trim()) body.token = token.value.trim();
    try { await put('/api/channels/telegram', body); token.value = ''; saved(); toast('Telegram saved'); reload(); }
    catch (x) { err.textContent = x.message; err.hidden = false; save.disabled = false; }
  }, { kind: 'primary' });
  const removeToken = t.token_set ? button('Remove token', async () => {
    try { await put('/api/channels/telegram', { token: '', on: false }); toast('Token removed'); reload(); } catch (x) { fail(x); }
  }, { kind: 'quiet small danger' }) : null;
  const testBtn = button('Send test message', async () => {
    try { await post('/api/channels/telegram/test'); toast('Test message sent'); } catch (x) { fail(x); }
  }, { kind: 'quiet', disabled: !t.token_set || !t.owner || !t.allowed });
  const status = t.running ? (t.error ? `On, but: ${t.error}` : 'On: listening for your messages.') : (t.error ? `Off: ${t.error}` : 'Off.');
  clear(slot, section('Telegram',
    t.allowed ? null : orgNote(),
    h('label', { class: 'check' }, on, h('span', null, 'Use the Telegram channel')),
    h('div', { class: 'signin-form' },
      field('Bot token', token, t.token_set ? 'Set. It is kept encrypted on this PC and never shown again.' : 'From BotFather. Kept encrypted on this PC; never shown again.'),
      field('Your Telegram user id', owner, 'Messages from anyone else are dropped unanswered.'),
      field('Level', segmented('Telegram level', LEVEL_WORDS, level, (v) => { level = v; }),
        'Watch only sends. Answer adds buttons, replies, notes and /stop. Start adds /goal, which runs in ask mode.'),
      err, h('div', { class: 'row' }, save, testBtn, removeToken)),
    h('p', { class: t.running && !t.error ? 'small muted' : 'small warn-text' }, status)));
  if (data.push) slot.append(pushCard(data.push, reload));
  for (const [name, title] of [['discord', 'Discord notices'], ['slack', 'Slack notices'], ['email', 'E-mail notices']]) {
    if (data[name]) slot.append(noticeCard(name, title, data[name], reload));
  }
}

// Discord, Slack and e-mail (docs/designs/channels.md, step 2): watch only. The secret (a webhook
// address, the SMTP password) is set only in a terminal, so this card never takes or shows it.
function noticeCard(name, title, p, reload) {
  const on = h('input', { type: 'checkbox', checked: p.on, disabled: !p.allowed });
  const goal = h('input', { type: 'checkbox', checked: p.goal });
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const mail = name === 'email';
  const input = (value, label, extra = {}) => h('input', { class: 'input mono', type: 'text', value: value == null ? '' : String(value), spellcheck: 'false', 'aria-label': label, ...extra });
  const f = mail ? {
    host: input(p.host, 'Mail server', { placeholder: 'smtp.example.com' }),
    port: input(p.port, 'Port', { inputmode: 'numeric' }),
    user: input(p.user, 'User name'),
    sender: input(p.sender, 'From', { placeholder: 'cuse@example.com' }),
    to: input((p.to || []).join(', '), 'To', { placeholder: 'you@example.com' }),
  } : null;
  let security = mail ? p.security : null;
  const save = button('Save', async () => {
    const saved = drafts.saving();
    save.disabled = true; err.hidden = true;
    const body = { on: on.checked, goal: goal.checked };
    if (mail) Object.assign(body, { host: f.host.value.trim(), port: f.port.value.trim() || 587, security, user: f.user.value.trim(), sender: f.sender.value.trim(), to: f.to.value.trim() });
    try { await put(`/api/channels/${name}`, body); saved(); toast(`${title} saved`); reload(); }
    catch (x) { err.textContent = x.message; err.hidden = false; save.disabled = false; }
  }, { kind: 'primary' });
  const testBtn = button('Send test notice', async () => {
    try { await post(`/api/channels/${name}/test`); toast('Test notice sent'); } catch (x) { fail(x); }
  }, { kind: 'quiet', disabled: !p.allowed || (!mail && !p.secret_set) });
  const secretWord = mail ? 'password' : 'webhook address';
  const status = p.running ? (p.error ? `On, but: ${p.error}` : 'On: notices are sent.') : (p.error ? `Off: ${p.error}` : 'Off.');
  return section(title,
    p.allowed ? null : orgNote(),
    h('p', { class: 'small muted' }, 'Tells you that a run needs you, that a call was refused, or that a run ended. It only tells: answer at the PC or in the phone app. ',
      'Notices say only what kind of thing happened, unless you include the goal.'),
    h('label', { class: 'check' }, on, h('span', null, `Send ${title.toLowerCase()}`)),
    h('div', { class: 'signin-form' },
      mail ? [
        field('Mail server', f.host, 'The SMTP server.'),
        field('Port', f.port, '587 for STARTTLS, 465 for SSL.'),
        field('Security', segmented('Mail security', [['starttls', 'STARTTLS'], ['ssl', 'SSL'], ['none', 'None']], security, (v) => { security = v; }),
          'None only to a server on this PC.'),
        field('User name', f.user, 'Leave empty if the server needs no sign-in.'),
        field('From', f.sender, ''),
        field('To', f.to, 'Up to five addresses, separated by commas.'),
      ] : null,
      h('p', { class: 'small muted' }, p.secret_set ? `The ${secretWord} is set, encrypted on this PC. ` : `No ${secretWord} is set. `,
        'Set or replace it in a terminal: ', h('code', null, `cuse channel secret ${name}`), '.'),
      h('label', { class: 'check' }, goal, h('span', null, 'Include the goal (its first 120 characters)')),
      err, h('div', { class: 'row' }, save, testBtn)),
    h('p', { class: p.running && !p.error ? 'small muted' : 'small warn-text' }, status));
}

// The push channel (docs/designs/channels.md): ntfy notices, watch only. The topic goes in only.
function pushCard(p, reload) {
  const on = h('input', { type: 'checkbox', checked: p.on, disabled: !p.allowed });
  const goal = h('input', { type: 'checkbox', checked: p.goal });
  const server = h('input', { class: 'input mono', type: 'text', value: p.server, spellcheck: 'false', 'aria-label': 'Push server' });
  const topic = h('input', { class: 'input mono', type: 'password', autocomplete: 'new-password', spellcheck: 'false', placeholder: p.topic_set ? 'A topic is set; type a new one to replace it' : '16 or more letters and digits', 'aria-label': 'Topic' });
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const save = button('Save', async () => {
    const saved = drafts.saving();
    save.disabled = true; err.hidden = true;
    const body = { on: on.checked, goal: goal.checked, server: server.value.trim() };
    if (topic.value.trim()) body.topic = topic.value.trim();
    try { await put('/api/channels/push', body); topic.value = ''; saved(); toast('Push saved'); reload(); }
    catch (x) { err.textContent = x.message; err.hidden = false; save.disabled = false; }
  }, { kind: 'primary' });
  const testBtn = button('Send test notice', async () => {
    try { await post('/api/channels/push/test'); toast('Test notice sent'); } catch (x) { fail(x); }
  }, { kind: 'quiet', disabled: !p.topic_set || !p.allowed });
  const status = p.running ? (p.error ? `On, but: ${p.error}` : 'On: notices are sent.') : (p.error ? `Off: ${p.error}` : 'Off.');
  return section('Push notices (ntfy)',
    p.allowed ? null : orgNote(),
    h('p', { class: 'small muted' }, 'Tells your phone, through an ntfy app, that a run needs you or ended. It only tells: answer at the PC or in the phone app. ',
      'Whoever knows the topic can read the notices, so they say only what kind of thing waits, unless you include the goal.'),
    h('label', { class: 'check' }, on, h('span', null, 'Send push notices')),
    h('div', { class: 'signin-form' },
      field('Server', server, 'https://ntfy.sh or your own ntfy server.'),
      field('Topic', topic, p.topic_set ? 'Set. Kept encrypted on this PC and never shown again.' : 'Subscribe to the same topic in the ntfy app. Kept encrypted on this PC.'),
      h('label', { class: 'check' }, goal, h('span', null, 'Include the goal (its first 120 characters)')),
      err, h('div', { class: 'row' }, save, testBtn)),
    h('p', { class: p.running && !p.error ? 'small muted' : 'small warn-text' }, status));
}

// Plugins (W22): shown only. A capability is on when trusted; enabling stays in the terminal,
// where `cuse plugin enable` shows exactly what will run.
async function plugins() {
  el.page.append(h('p', { class: 'small muted' }, 'Each plugin’s hooks, MCP servers and tools stay off until you enable them in a terminal with ',
    h('code', null, 'cuse plugin enable <name> <capability>'), ', which shows exactly what will run first. A changed file turns it off again.'));
  const shippedSlot = h('div');
  const slot = h('div', null, skeleton(2));
  el.page.append(section('Plugins that come with cuse', shippedSlot), section('Installed', slot));
  // Shipped plugins as a tick list: ticking one and pressing Add installs it (prompt-only parts).
  get('/api/plugins/defaults').then((rows) => {
    if (!rows.length) { clear(shippedSlot, h('p', { class: 'empty' }, 'None shipped with this version.')); return; }
    const boxes = rows.map((r) => ({ r, box: h('input', { type: 'checkbox', checked: r.installed, disabled: r.installed }) }));
    const add = button('Add ticked plugins', async () => {
      const names = boxes.filter((b) => b.box.checked && !b.r.installed).map((b) => b.r.name);
      if (!names.length) { toast('Tick a plugin first.'); return; }
      const saved = drafts.saving();
      try { const { installed } = await post('/api/plugins', { defaults: names }); saved(); toast(`Added ${installed.join(', ') || 'nothing new'}.`); render(); }
      catch (e) { toast(e.message, 'error'); }
    }, { kind: 'primary' });
    clear(shippedSlot, h('div', { class: 'tick-list' }, boxes.map(({ r, box }) => h('label', { class: 'check tick-row' }, box,
      h('span', null, h('strong', null, r.name), r.installed ? h('span', { class: 'small muted' }, ' · installed') : null,
        r.description ? h('span', { class: 'small muted block' }, r.description) : null)))),
    h('div', { class: 'row' }, add));
  }).catch(() => clear(shippedSlot, h('p', { class: 'small muted' }, 'The shipped plugins need a newer cuse server.')));
  let list;
  try { list = await get('/api/plugins'); } catch (e) { clear(slot, errorBox(e)); return; }
  if (!list.length) { clear(slot, h('p', { class: 'empty' }, 'No plugins. Add one with cuse plugin add <folder>.')); return; }
  const capWord = (v) => (v === 'trusted' ? ['on', 'On'] : String(v).startsWith('broken') ? ['bad', `Off (${String(v).replace(/^broken:?\s*/, '') || 'broken'})`]
    : v === 'changed' ? ['off', 'Off (changed since enabled)'] : v === 'locked' ? ['off', 'Off (set by your organization)'] : ['off', 'Off']);
  clear(slot, h('div', { class: 'signin-list' }, list.map((p) => h('div', { class: 'plugin-row' },
    h('div', { class: 'mcp-line' }, h('strong', null, p.name), p.version ? h('span', { class: 'small muted mono' }, `v${p.version}`) : null),
    p.description ? h('p', { class: 'small muted' }, p.description) : null,
    p.problem ? h('p', { class: 'small error-text' }, `off: ${p.problem}`) : null,
    h('dl', { class: 'plugin-caps' }, Object.entries(p.caps || {}).map(([k, v]) => {
      const [cls, word] = capWord(v);
      return h('div', { class: 'drow' }, h('dt', null, k === 'mcp' ? 'MCP servers' : k[0].toUpperCase() + k.slice(1)), h('dd', null, h('span', { class: `chip-state st-${cls}` }, word)));
    })),
    p.path ? h('p', { class: 'small muted mono wrap' }, p.path) : null))));
}

// --- Profiles (docs/designs/profiles-app.md) ---
// What stays the same from task to task: the browser, the tool sets, the MCP servers and the
// hooks. Mode, model, effort and the one-off ticks are chosen with each task, never here.

export const TOOLSETS = { core: 'Core', browser: 'Browser', app: 'Apps', shell: 'Shell', files: 'Files', web: 'Web', system: 'System', agents: 'Sub-agents', memory: 'Memory', mcp: 'MCP servers', screen: 'Screen',
  artifacts: 'Pages', media: 'Pictures and sound', documents: 'Documents', terminal: 'Terminal programs', settings: 'Its own settings' };
const PROFILE_NAME = /^[a-z0-9][a-z0-9_-]{0,40}$/;
const profilesUi = { pick: '' };

// A list of names a profile may narrow: "as Settings says" (null), or only the ticked ones. A name the
// profile holds and `known` does not (a server that is gone, a tool set of a newer cuse) is shown too, and
// one in `kept` stays as it is: saving never drops what the person did not untick.
function namePicker(label, known, chosen, allWords, emptyWords, kept = []) {
  const all = [...known, ...(chosen || []).filter((n) => !known.includes(n) && !kept.includes(n))];
  const stays = (chosen || []).filter((n) => kept.includes(n));
  const own = h('input', { type: 'checkbox', checked: chosen != null });
  const boxes = all.map((n) => ({ n, box: h('input', { type: 'checkbox', value: n, checked: chosen == null || chosen.includes(n) }) }));
  const list = h('div', { class: 'chips', role: 'group', 'aria-label': label, hidden: chosen == null },
    boxes.length ? boxes.map(({ n, box }) => h('label', { class: 'chip' }, box, h('span', { class: 'mono' }, n))) : h('span', { class: 'small muted' }, emptyWords));
  own.addEventListener('change', () => { list.hidden = !own.checked; });
  return {
    el: h('div', { class: 'pf-pick' }, h('label', { class: 'check' }, own, h('span', null, `Only some ${label}`), h('span', { class: 'small muted' }, own.checked ? '' : ` · ${allWords}`)), list),
    value: () => (own.checked ? [...stays, ...boxes.filter((b) => b.box.checked).map((b) => b.n)] : null),
  };
}

async function profilesPage() {
  el.page.append(h('p', { class: 'small muted' }, 'A profile is what stays the same from task to task: the browser, the tool sets, the MCP servers and the hooks. Pick one under the box on New task. Mode, model and effort are chosen with each task.'));
  const slot = h('div', null, skeleton(3));
  el.page.append(slot);
  let list, mcpRows = [], hookRows = [];
  try {
    [list, { servers: mcpRows }, { hooks: hookRows }] = await Promise.all([get('/api/profiles'), get('/api/mcp').catch(() => ({ servers: [] })), get('/api/hooks').catch(() => ({ hooks: [] }))]);
  } catch (e) { clear(slot, errorBox(`The profiles could not be loaded. ${e.message}`, () => render())); return; }
  if (!list.some((p) => p.name === profilesUi.pick)) profilesUi.pick = list[0]?.name || 'default';
  const tabs = h('div', { class: 'pf-tabs', role: 'tablist', 'aria-label': 'Profiles' }, list.map((p) => h('button', {
    type: 'button', role: 'tab', class: `pf-tab${p.name === profilesUi.pick ? ' on' : ''}`, 'aria-selected': String(p.name === profilesUi.pick),
    onclick: () => { profilesUi.pick = p.name; render(); },
  }, h('span', { class: 'mono' }, p.name), drafts.waiting('profiles', `profile:${p.name}`).includes(`profile:${p.name}`) ? unsaved() : null, p.editable ? null : h('span', { class: 'pf-level' }, p.level))),
  button('New profile', () => newProfile(list), { kind: 'quiet small', icon: 'plus' }));
  const editor = h('div', null, skeleton(3));
  clear(slot, tabs, editor);
  let p;
  try { p = await get(`/api/profiles/${enc(profilesUi.pick)}`); } catch (e) { clear(editor, errorBox(e)); return; }
  drawProfile(editor, p, mcpRows.filter((s) => s.configured !== false).map((s) => s.name), hookRows.map((k) => k.name).filter(Boolean), hookRows.some((k) => !k.name));
}

function drawProfile(editor, p, servers, hookNames, unnamedHooks) {
  const ro = !p.editable;
  editor.dataset.draft = `profile:${p.name}`;
  const isDefault = p.name === 'default';
  const name = h('input', { class: 'input mono', type: 'text', value: p.name, disabled: ro || isDefault, spellcheck: 'false', 'aria-label': 'Profile name' });
  const desc = h('input', { class: 'input', type: 'text', value: p.description || '', disabled: ro, maxlength: 200, 'aria-label': 'Description', placeholder: 'What this profile is for' });
  const settingsBrowser = (BROWSERS.find(([k]) => k === (state.info?.config?.browser?.use || 'own')) || BROWSERS[1])[1];
  const browser = createSelect('Browser', [['', 'As Settings says', `Settings › Workspace: ${settingsBrowser}`], ...BROWSERS], p.browser || '', { cls: 'input' });
  browser.disabled = ro;
  const denied = new Set(locks().toolsets_denied || []);
  const toolsAll = Object.keys(TOOLSETS).filter((k) => k !== 'core' && !denied.has(k));
  // Core is in every run; one the organization turned off comes back when it allows it again.
  const tools = namePicker('tool sets', toolsAll, p.toolsets, 'what Settings turns on', '', ['core', ...denied]);
  tools.el.querySelectorAll('.chip .mono').forEach((s) => { s.textContent = TOOLSETS[s.textContent] || s.textContent; s.classList.remove('mono'); });
  const mcp = namePicker('MCP servers', servers, p.mcp, 'every server in Hooks and MCP', 'No MCP servers yet: add one in Hooks and MCP.');
  const hooks = namePicker('hooks', hookNames, p.hooks, 'every hook in Hooks and MCP', 'No named hooks yet: add one in Hooks and MCP.');
  if (ro) editor.classList.add('pf-ro');
  const save = button('Save profile', async () => {
    const saved = drafts.saving(editor);
    const rename = name.value.trim();
    if (!isDefault && !PROFILE_NAME.test(rename)) { toast('A profile name is lower-case letters, digits, - and _.', 'error'); return; }
    try {
      const got = await put(`/api/profiles/${enc(p.name)}`, {
        description: desc.value.trim() || null, browser: browser.value || null, toolsets: tools.value(), mcp: mcp.value(), hooks: hooks.value(),
        ...(rename !== p.name && !isDefault ? { rename } : {}),
      });
      saved(); profilesUi.pick = got.name; toast(`Profile ${got.name} saved.`); render();
    } catch (e) { fail(e); }
  }, { kind: 'primary', disabled: ro });
  const dup = button('Duplicate', async () => {
    const list = await get('/api/profiles').catch(() => []);
    let n = `${p.name}-copy`, i = 2;
    while (list.some((x) => x.name === n)) n = `${p.name}-copy-${i++}`;
    try {
      await put(`/api/profiles/${enc(n)}`, { copy: p.name });      // the whole file: a mode or limit set there too
      profilesUi.pick = n; toast(`Made ${n}.`); render();
    } catch (e) { fail(e); }
  }, { kind: 'quiet' });
  const remove = button(isDefault ? 'Reset' : 'Delete', async () => {
    if (!confirmByHand(isDefault ? 'Reset the default profile to the settings as they are?' : `Delete the profile ${p.name}?`)) return;
    try { await del(`/api/profiles/${enc(p.name)}`); drafts.saving(editor)(); profilesUi.pick = 'default'; toast(isDefault ? 'Default profile reset.' : `Deleted ${p.name}.`); render(); }
    catch (e) { fail(e); }
  }, { kind: 'quiet danger', disabled: ro });
  clear(editor, section('',
    ro ? h('p', { class: 'nt-hint' }, icon('info'), `From the ${p.level}: it may only narrow, and it is changed in its file.`) : null,
    h('div', { class: 'pf-grid' }, field('Name', name, isDefault ? 'The default profile keeps its name.' : null), field('Description', desc)),
    field('Browser', browser, 'Where the agent browses in every task this profile starts.'),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, 'Tool sets'), tools.el),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, 'MCP servers'), mcp.el),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, 'Hooks'), hooks.el,
      unnamedHooks ? h('span', { class: 'small muted' }, 'A hook without a name is off under a profile that picks hooks. Name it in Hooks and MCP.') : null),
    p.other?.length ? h('p', { class: 'small muted' }, `Also set in the file: ${p.other.join(', ')}. The task’s own choices override them.`) : null,
    h('p', { class: 'small muted mono wrap' }, p.path),
    h('div', { class: 'row' }, save, dup, remove)));
}

function newProfile(list) {
  const name = h('input', { class: 'input mono', type: 'text', placeholder: 'research', spellcheck: 'false', 'aria-label': 'New profile name' });
  const make = button('Make profile', async () => {
    const n = name.value.trim();
    if (!PROFILE_NAME.test(n)) { toast('A profile name is lower-case letters, digits, - and _.', 'error'); name.focus(); return; }
    if (list.some((p) => p.name === n)) { toast(`There is a profile ${n} already.`, 'error'); return; }
    try { await put(`/api/profiles/${enc(n)}`, { description: null }); profilesUi.pick = n; render(); } catch (e) { fail(e); }
  }, { kind: 'primary' });
  name.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); armKey(ev, name); make.click(); } });
  const box = el.page.querySelector('.pf-new') || h('div', { class: 'pf-new', dataset: { saves: '' } });
  clear(box, section('New profile', h('div', { class: 'row' }, name, make, button('Cancel', () => box.remove(), { kind: 'quiet' }))));
  el.page.querySelector('.pf-tabs')?.after(box);
  name.focus();
}

// --- Hooks and MCP (docs/designs/profiles-app.md) ---
// Written to cuse.toml after the same checks a run makes; nothing is written when an entry is wrong.

const HOOK_EVENT_WORDS = {
  session_start: 'A session starts', run_start: 'A run starts', prompt: 'A prompt is sent', before_tool: 'Before a tool runs',
  approval: 'An approval is asked', after_tool: 'After a tool ran', verify: 'The result is checked', finish: 'The agent says it is done',
  before_compact: 'Before the context is compacted', after_compact: 'After the context is compacted', run_end: 'A run ends',
  session_end: 'A session ends', model_reply: 'The model replies', question: 'A question is asked', stall: 'The run stalls',
  note: 'A note is made', route: 'A model is chosen',
};
const HOOK_KIND_WORDS = { command: ['Command', 'Runs a command with the event on stdin'], log: ['Log', 'Appends each event to a file'],
  tests: ['Tests', 'Runs the tests after files change'], facts: ['Facts', 'Adds a file or a command’s output at run start'] };
const EFFECT_WORDS = [['read', 'Reads only', 'Never asked about in ask mode'], ['act', 'Acts', 'Clicks and types somewhere'],
  ['write', 'Writes', 'Changes files or data'], ['exec', 'Runs programs', 'Starts commands'], ['external', 'Reaches outside', 'The default: treated with the most care']];
const connUi = { hookEdit: null, mcpEdit: null };

async function connections() {
  el.page.append(h('p', { class: 'small muted' }, 'Hooks run your own commands at fixed points of a run; MCP servers add tools. Both are saved to cuse.toml after the same checks a run makes. A new or changed MCP tool still waits for your approval the first time it is used.'));
  const servers = h('div', null, skeleton(2));
  const hooksSlot = h('div', null, skeleton(2));
  el.page.append(section('MCP servers', servers), section('Hooks', hooksSlot));
  drawServers(servers);
  drawHooks(hooksSlot);
}

const linesOf = (t) => String(t || '').split('\n').map((x) => x.trim()).filter(Boolean);

async function drawServers(slot) {
  let rows;
  try { ({ servers: rows } = await get('/api/mcp')); } catch (e) { clear(slot, errorBox(`The servers could not be loaded. ${e.message}`, () => render())); return; }
  // One chip per server: running, idle (stopped for idling, starts again on use), failed (off
  // until the next run) or error; then version, tools, restarts and what is held for approval.
  const chipOf = (s) => (s.failed ? ['failed', 'Failed'] : s.state === 'failed' ? ['error', 'Error'] : s.idle ? ['idle', 'Idle'] : s.state === 'running' ? ['running', 'Running'] : ['idle', 'Not started yet']);
  const add = button('Add server', () => { connUi.mcpEdit = ''; drawServers(slot); }, { kind: 'quiet small', icon: 'plus' });
  const items = rows.map((s) => connUi.mcpEdit === s.name ? h('div', { class: 'cx-edit' }) : h('div', { class: 'cx-row' },
    h('div', { class: 'cx-main' },
      h('div', { class: 'mcp-line' }, h('strong', { class: 'mono' }, s.name), h('span', { class: `chip-state st-${chipOf(s)[0]}` }, chipOf(s)[1]),
        s.version ? h('span', { class: 'small muted mono' }, `v${s.version}`) : null,
        h('span', { class: 'small muted' }, `${s.tools.length} tool${s.tools.length === 1 ? '' : 's'}`),
        s.restarts ? h('span', { class: 'small muted' }, `${s.restarts} restart${s.restarts === 1 ? '' : 's'} this run`) : null),
      s.command ? h('div', { class: 'mono small muted wrap' }, s.command) : null,
      s.failed ? h('div', { class: 'small error-text wrap' }, `Off until the next run: ${s.failed}`) : null,
      s.held?.length ? h('div', { class: 'small warn-text wrap' }, `${s.held.length} held for approval: ${s.held.join(', ')}. Approve them with `, h('code', null, `cuse mcp approve ${s.name}`)) : null,
      s.error ? h('div', { class: 'small error-text wrap' }, s.error) : null),
    s.configured === false ? h('span', { class: 'small muted' }, s.switch ? 'Turned on in Workspace' : 'From a plugin or project') : h('div', { class: 'cx-acts' },
      button('Edit', () => { connUi.mcpEdit = s.name; drawServers(slot); }, { kind: 'quiet small' }),
      button('Delete', async () => {
        if (!confirmByHand(`Delete the MCP server ${s.name} from cuse.toml?`)) return;
        try { await del(`/api/mcp/${enc(s.name)}`); toast(`Deleted ${s.name}.`); drawServers(slot); } catch (e) { fail(e); }
      }, { kind: 'quiet small danger' }))));
  clear(slot, rows.length || connUi.mcpEdit === '' ? h('div', { class: 'cx-list' }, items) : h('p', { class: 'empty' }, 'MCP servers you add appear here, with their state and tools.'),
    connUi.mcpEdit === '' ? h('div', { class: 'cx-edit' }) : h('div', { class: 'row' }, add));
  const box = slot.querySelector('.cx-edit');
  if (!box) return;
  let entry = {};
  if (connUi.mcpEdit) {
    try { ({ entry } = await get(`/api/mcp/${enc(connUi.mcpEdit)}`)); } catch (e) { clear(box, errorBox(e)); return; }
  }
  serverForm(box, connUi.mcpEdit, entry, () => { connUi.mcpEdit = null; drawServers(slot); });
}

function serverForm(box, old, entry, done) {
  const isUrl = 'url' in entry;
  const name = h('input', { class: 'input mono', type: 'text', value: old || '', placeholder: 'files', spellcheck: 'false', 'aria-label': 'Server name' });
  let kind = isUrl ? 'url' : 'command';
  const command = h('input', { class: 'input mono', type: 'text', value: entry.command || '', placeholder: 'npx', spellcheck: 'false', 'aria-label': 'Command' });
  const args = h('textarea', { class: 'input mono', rows: 3, spellcheck: 'false', 'aria-label': 'Arguments, one per line', placeholder: '-y\n@modelcontextprotocol/server-filesystem\nC:\\Users\\you\\Documents' });
  args.value = (entry.args || []).join('\n');
  const cwd = h('input', { class: 'input mono', type: 'text', value: entry.cwd || '', spellcheck: 'false', 'aria-label': 'Working folder' });
  const env = h('textarea', { class: 'input mono', rows: 2, spellcheck: 'false', 'aria-label': 'Environment, one NAME=value per line', placeholder: 'LOG_LEVEL=info' });
  env.value = Object.entries(entry.env || {}).map(([k, v]) => `${k}=${v}`).join('\n');
  const url = h('input', { class: 'input mono', type: 'text', value: entry.url || '', placeholder: 'https://example.com/mcp', spellcheck: 'false', 'aria-label': 'Address' });
  const auth = createSelect('Sign-in', [['', 'None', 'The server needs no sign-in'], ['key', 'A stored key', 'Named below; the key itself is saved under Models and keys'], ['oauth', 'OAuth', 'Sign in once with cuse mcp login']],
    entry.auth === 'oauth' ? 'oauth' : entry.key ? 'key' : '', { cls: 'input' });
  const key = h('input', { class: 'input mono', type: 'text', value: entry.key || '', spellcheck: 'false', 'aria-label': 'Key name' });
  const effect = createSelect('Effect', EFFECT_WORDS, entry.effect || 'external', { cls: 'input' });
  const tools = h('input', { class: 'input mono', type: 'text', value: (entry.tools || []).join(', '), placeholder: 'All tools', spellcheck: 'false', 'aria-label': 'Only these tools' });
  const timeout = h('input', { class: 'input', type: 'number', min: 1, step: 1, value: entry.timeout ?? '', placeholder: 'Default', 'aria-label': 'Timeout in seconds' });
  const progPart = h('div', { class: 'cx-part' }, field('Command', command, 'The program that starts the server.'), field('Arguments', args, 'One per line.'),
    h('div', { class: 'pf-grid' }, field('Working folder', cwd), field('Environment', env, 'One NAME=value per line. Keys belong under Models and keys.')));
  const keyField = field('Key name', key);
  const urlPart = h('div', { class: 'cx-part' }, field('Address', url, 'https://, or http://localhost for a server on this PC.'), h('div', { class: 'pf-grid' }, field('Sign-in', auth), keyField));
  const syncKind = () => { progPart.hidden = kind !== 'command'; urlPart.hidden = kind !== 'url'; keyField.hidden = auth.value !== 'key'; };
  auth.addEventListener('change', syncKind);
  const kinds = segmented('Server kind', [['command', 'Program'], ['url', 'Web address']], kind, (k) => { kind = k; syncKind(); });
  syncKind();
  const save = button(old ? 'Save server' : 'Add server', async () => {
    const n = name.value.trim();
    const pairs = linesOf(env.value).map((l) => [l.slice(0, l.indexOf('=')).trim(), l.slice(l.indexOf('=') + 1)]);
    if (pairs.some(([k]) => !k)) { toast('Each environment line is NAME=value.', 'error'); return; }
    // What the form does not show (headers, effects per tool, sandbox...) is kept as it was.
    const out = { ...entry };
    for (const k of ['command', 'args', 'cwd', 'env', 'url', 'auth', 'key', 'transport', 'client_id', 'scope']) delete out[k];
    if (kind === 'command') Object.assign(out, { command: command.value.trim(), args: linesOf(args.value), cwd: cwd.value.trim(), env: Object.fromEntries(pairs) });
    else Object.assign(out, { url: url.value.trim(), ...(auth.value === 'oauth' ? { auth: 'oauth' } : {}), ...(auth.value === 'key' ? { key: key.value.trim() } : {}),
      ...Object.fromEntries(['transport', 'client_id', 'scope'].filter((k) => k in entry).map((k) => [k, entry[k]])) });
    out.effect = effect.value === 'external' && !('effect' in entry) ? null : effect.value;
    out.tools = tools.value.split(',').map((x) => x.trim()).filter(Boolean);
    out.timeout = timeout.value ? Number(timeout.value) : null;
    const saved = drafts.saving();
    try {
      await put(`/api/mcp/${enc(old || n)}`, { entry: out, ...(old && n !== old ? { rename: n } : {}), ...(old ? {} : { new: true }) }); saved();
      toast(`Server ${n} saved. It starts with the next run.`); done();
    } catch (e) { fail(e); }
  }, { kind: 'primary' });
  clear(box, section(old ? `Edit ${old}` : 'Add a server',
    h('div', { class: 'pf-grid' }, field('Name', name, 'Letters, digits, - and _. Tools are named mcp__<name>__<tool>.'), h('div', { class: 'field' }, h('span', { class: 'field-label' }, 'Kind'), kinds)),
    progPart, urlPart,
    h('div', { class: 'pf-grid' }, field('Effect', effect, 'What its tools do, so cuse knows when to ask you.'), field('Timeout (seconds)', timeout)),
    field('Only these tools', tools, 'Comma-separated. Empty: every tool the server offers.'),
    h('div', { class: 'row' }, save, button('Cancel', done, { kind: 'quiet' }))));
  name.focus();
}

async function drawHooks(slot) {
  let data;
  try { data = await get('/api/hooks'); } catch (e) { clear(slot, errorBox(`The hooks could not be loaded. ${e.message}`, () => render())); return; }
  const rows = data.hooks || [];
  const events = data.events || Object.keys(HOOK_EVENT_WORDS);
  const kinds = data.kinds || Object.keys(HOOK_KIND_WORDS);
  const saveAll = async (list, renamed, words) => {
    const saved = drafts.saving();
    try { await put('/api/hooks', { hooks: list, renamed }); saved(); toast(words); connUi.hookEdit = null; drawHooks(slot); } catch (e) { fail(e); }
  };
  const clean = (k) => Object.fromEntries(Object.entries(k).filter(([, v]) => v !== null && v !== '' && v !== undefined));
  const items = rows.map((k, i) => connUi.hookEdit === i ? h('div', { class: 'cx-edit' }) : h('div', { class: 'cx-row' },
    h('div', { class: 'cx-main' },
      h('div', { class: 'mcp-line' }, h('strong', { class: 'mono' }, k.name || `hook ${i + 1}`), h('span', { class: 'chip-state st-idle' }, HOOK_EVENT_WORDS[k.on] || k.on || '—'),
        k.kind && k.kind !== 'command' ? h('span', { class: 'small muted' }, (HOOK_KIND_WORDS[k.kind] || [k.kind])[0]) : null,
        k.match ? h('span', { class: 'small muted mono' }, k.match) : null,
        k.timeout ? h('span', { class: 'small muted' }, `${k.timeout} s at most`) : null),
      h('div', { class: 'mono small muted wrap' }, String(k.run || k.path || '')),
      k.name ? null : h('div', { class: 'small muted' }, 'No name: a profile that picks hooks leaves it off.')),
    h('div', { class: 'cx-acts' },
      button('Edit', () => { connUi.hookEdit = i; drawHooks(slot); }, { kind: 'quiet small' }),
      button('Delete', () => {
        if (!confirmByHand(`Delete the hook ${k.name || i + 1} from cuse.toml?`)) return;
        saveAll(rows.filter((_, j) => j !== i).map(clean), {}, 'Hook deleted.');
      }, { kind: 'quiet small danger' }))));
  // Hooks a run gets from elsewhere (a trusted plugin, an override file): shown, never saved here.
  const elsewhere = (data.elsewhere || []).length ? h('div', { class: 'cx-else' },
    h('p', { class: 'small muted' }, 'Also run, from a plugin or an override file. Change them there:'),
    (data.elsewhere || []).map((k) => h('div', { class: 'mono small muted wrap' }, `${HOOK_EVENT_WORDS[k.on] || k.on}: ${k.run || k.path || ''}`))) : null;
  clear(slot, rows.length || connUi.hookEdit === -1 ? h('div', { class: 'cx-list' }, items) : h('p', { class: 'empty' }, 'Hooks you add appear here, with the moment each one runs.'),
    elsewhere,
    connUi.hookEdit === -1 ? h('div', { class: 'cx-edit' }) : h('div', { class: 'row' }, button('Add hook', () => { connUi.hookEdit = -1; drawHooks(slot); }, { kind: 'quiet small', icon: 'plus' })));
  const box = slot.querySelector('.cx-edit');
  if (!box) return;
  const i = connUi.hookEdit, k = i >= 0 ? rows[i] : { on: 'before_tool', kind: 'command' };
  const name = h('input', { class: 'input mono', type: 'text', value: k.name || '', placeholder: 'check-shell', spellcheck: 'false', 'aria-label': 'Hook name' });
  const on = createSelect('When', events.map((e) => [e, HOOK_EVENT_WORDS[e] || e, e]), k.on || 'before_tool', { cls: 'input' });
  const kind = createSelect('Kind', kinds.map((x) => [x, ...(HOOK_KIND_WORDS[x] || [x, ''])]), k.kind || 'command', { cls: 'input' });
  const match = h('input', { class: 'input mono', type: 'text', value: k.match || '', placeholder: 'shell_*', spellcheck: 'false', 'aria-label': 'Tools it watches' });
  const run = h('input', { class: 'input mono', type: 'text', value: k.run || '', placeholder: 'python check.py', spellcheck: 'false', 'aria-label': 'Command' });
  const path = h('input', { class: 'input mono', type: 'text', value: k.path || '', spellcheck: 'false', 'aria-label': 'File' });
  const matchPath = h('input', { class: 'input mono', type: 'text', value: k.match_path || '', placeholder: '*.py', spellcheck: 'false', 'aria-label': 'Changed files' });
  const timeout = h('input', { class: 'input', type: 'number', min: 1, max: 120, step: 1, value: k.timeout ?? '', placeholder: '10', 'aria-label': 'Timeout in seconds' });
  const matchF = field('Tools it watches', match, 'A tool-name pattern. Empty: every tool.');
  const runF = field('Command', run, 'Gets the event as JSON on stdin. Exit 2 blocks where the event allows it.');
  const pathF = field('File', path);
  const matchPathF = field('Changed files', matchPath, 'Which changed files start the tests.');
  const sync = () => {
    const kd = kind.value;
    matchF.hidden = !['before_tool', 'after_tool'].includes(on.value) || kd === 'facts';
    runF.hidden = kd === 'log'; pathF.hidden = !['log', 'facts'].includes(kd); matchPathF.hidden = kd !== 'tests';
    pathF.querySelector('.field-label').textContent = kd === 'log' ? 'Log file' : 'File to read (or use a command)';
  };
  on.addEventListener('change', sync); kind.addEventListener('change', sync); sync();
  const save = button(i >= 0 ? 'Save hook' : 'Add hook', () => {
    const kd = kind.value;
    const one = clean({ name: name.value.trim(), on: on.value, kind: kd === 'command' ? null : kd, match: matchF.hidden ? null : match.value.trim(),
      run: runF.hidden ? null : run.value.trim(), path: pathF.hidden ? null : path.value.trim(), match_path: matchPathF.hidden ? null : matchPath.value.trim(),
      timeout: timeout.value ? Number(timeout.value) : null });
    const list = rows.map(clean);
    if (i >= 0) list[i] = one; else list.push(one);
    const renamed = i >= 0 && k.name && one.name && k.name !== one.name ? { [k.name]: one.name } : {};
    saveAll(list, renamed, i >= 0 ? 'Hook saved.' : 'Hook added. It runs from the next run.');
  }, { kind: 'primary' });
  clear(box, section(i >= 0 ? `Edit ${k.name || `hook ${i + 1}`}` : 'Add a hook',
    h('div', { class: 'pf-grid' }, field('Name', name, 'Profiles pick hooks by name.'), field('Kind', kind)),
    h('div', { class: 'pf-grid' }, field('When', on), field('Timeout (seconds)', timeout, '120 at most.')),
    matchF, runF, pathF, matchPathF,
    h('div', { class: 'row' }, save, button('Cancel', () => { connUi.hookEdit = null; drawHooks(slot); }, { kind: 'quiet' }))));
  name.focus();
}
