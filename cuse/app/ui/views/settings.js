// Settings: a page with sections. Models and keys, Permissions, Limits, Memory, Skills, About.
import { createSelect } from '../ui/select.js';
import { segmented } from '../ui/segmented.js';
import { h, clear, button, iconButton, copyText } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, on, MODES, GLYPHS } from '../store.js';
import { get, put, post, del, enc } from '../api.js';
import { toast, refreshInfo, closeSettings, setTheme, setFrame, setLayout, setReduceMotion, setGlyph } from '../app.js';
import { skeleton, errorBox } from './run.js';
import { showResult, openDiagnostics } from './sheets.js';
import { qrMatrix } from '../vendor/qrcode.js';
import { byHand, confirmByHand, editedByHand } from '../ui/gesture.js';

const SECTIONS = [
  ['models', 'Models and keys', 'cpu'], ['permissions', 'Permissions', 'shield'], ['signins', 'Sign-ins', 'key'], ['devices', 'Devices', 'globe'], ['channels', 'Channels', 'send'], ['trust', 'Trust', 'shield'], ['limits', 'Limits', 'gauge'],
  ['workspace', 'Workspace', 'folder'], ['memory', 'Memory', 'bookmark'], ['skills', 'Skills', 'book'], ['connections', 'Connections', 'branch'], ['plugins', 'Plugins', 'layers'],['appearance', 'Appearance', 'sun'], ['about', 'About', 'info'],
];
// Where the agent browses, with what each choice means for the person.
export const BROWSERS = [
  ['headless', 'Hidden browser', 'Nothing on screen; no access to your sign-ins'],
  ['own', 'Separate visible browser', 'A window of its own you can watch; your profile untouched'],
  ['everyday', 'Your current browser (experimental)', 'Your tabs and sign-ins are in reach. Less isolated'],
];
const ROLES = { driver: 'Main model', strong: 'For hard steps', helper: 'Sub-agents', checker: 'Checks the result', vision: 'Reads the screen' };

let el = {};

// Settings floats over the place it was opened from (docs/designs/app-v3.md, "Less, and a new way
// around"): a panel from the right with its own sections; the task or Harness stays beneath.
// Esc, the close button or a press on the shade closes it, and focus goes back to where it was.
export function mountSettings() {
  el.root = h('div', { class: 'settings', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Settings' });
  el.shade = h('div', { class: 'set-shade', hidden: true, onmousedown: (ev) => { if (ev.target === el.shade) closeSettings(); } }, el.root);
  el.root.addEventListener('keydown', (ev) => { if (ev.key === 'Tab') trapIn(ev, el.root); });
  document.getElementById('layer').append(el.shade);
  on(['view', 'section'], render);
  // Limits is rebuilt on new info only while it holds no unsaved change (a rebuild would lose it).
  on(['info'], () => { if (state.view === 'settings' && ['models', 'permissions', 'limits', 'workspace', 'about'].includes(state.section) && !(state.section === 'limits' && limitsUi.dirty)) render(); });
}

let before = null;
function render() {
  const open = state.view === 'settings';
  const was = !el.shade.hidden;
  el.shade.hidden = !open;
  // The task or Harness beneath is out of reach; the title bar stays live (a place there closes Settings).
  document.querySelector('.frame').toggleAttribute('inert', open);
  if (!open) { if (was && before && document.contains(before)) before.focus({ preventScroll: true }); before = null; return; }
  if (!was) { before = document.activeElement; requestAnimationFrame(() => el.root.querySelector('.set-link.on')?.focus({ preventScroll: true })); }
  // The page is rebuilt: a section link that had focus gets it back (it was lost to <body>).
  const had = document.activeElement?.closest?.('.set-nav') ? document.activeElement.dataset.k || 'back' : null;
  const nav = h('nav', { class: 'set-nav', 'aria-label': 'Settings sections' },
    h('div', { class: 'set-head' }, h('h2', { class: 'set-name' }, 'Settings'), iconButton('x', 'Close settings (Esc)', closeSettings)),
    SECTIONS.map(([k, label, ic]) => h('button', {
      class: `set-link${state.section === k ? ' on' : ''}`, type: 'button', 'aria-current': state.section === k ? 'true' : null,
      onclick: () => set({ section: k }), dataset: { k },
    }, icon(ic), h('span', null, label))));
  el.page = h('div', { class: 'set-page' });
  clear(el.root, nav, h('div', { class: 'set-scroll' }, el.page));
  const title = SECTIONS.find(([k]) => k === state.section)?.[1] || '';
  el.page.append(h('h1', { class: 'set-title' }, title));
  ({ models, permissions, signins, devices, channels, trust, limits, workspace, memory, skills, connections, plugins, appearance, about })[state.section]?.();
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

async function saveSettings(patch, what) {
  try { await put('/api/settings', patch); await refreshInfo(); toast(`${what} saved.`); }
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
  effortBlock();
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
    ev.currentTarget.disabled = true; showResult(result, null);
    try { showResult(result, await post(`/api/providers/${enc(p.name)}/test`)); } catch (e) { showResult(result, { ok: false, detail: e.message }); }
    ev.currentTarget.disabled = false;
  }, { kind: 'quiet' });
  const allowed = locks().providers_allowed;
  if (allowed && !allowed.includes(p.name)) return h('div', { class: 'provider locked', title: ORG },
    h('div', { class: 'provider-head' }, h('strong', null, p.name)), orgNote());
  return h('div', { class: 'provider' },
    h('div', { class: 'provider-head' },
      h('div', null, h('div', { class: 'provider-name' }, p.name), h('div', { class: 'small muted mono' }, p.url)),
      h('span', { class: 'spacer' }),
      needsKey ? h('span', { class: `pill${p.has_key ? ' ok' : ''}` }, p.has_key ? 'Key saved' : 'No key') : h('span', { class: 'pill' }, 'Local, no key')),
    needsKey ? h('div', { class: 'row' }, key,
      button('Save key', async () => {
        if (!key.value.trim()) return key.focus();
        try { await put(`/api/keys/${enc(p.name)}`, { key: key.value.trim() }); key.value = ''; await refreshInfo(); toast(`Key for ${p.name} saved.`); } catch (e) { fail(e); }
      }),
      p.has_key ? button('Remove key', async () => {
        try { await del(`/api/keys/${enc(p.name)}`); await refreshInfo(); toast(`Key for ${p.name} removed.`); } catch (e) { fail(e); }
      }, { kind: 'quiet' }) : null,
      test) : h('div', { class: 'row' }, addr = h('input', { class: 'input mono', type: 'text', value: p.url, spellcheck: 'false', 'aria-label': `${p.name} address` }),
      button('Save address', async () => {
        try { await put('/api/settings', { providers: { [p.name]: { kind: p.kind, url: addr.value.trim() } } }); await refreshInfo(); toast(`Address for ${p.name} saved.`); } catch (e) { fail(e); }
      }), test),
    result);
}

// --- Permissions ---

const MODE_INFO = MODES;
const LISTS = [['deny', 'Never allow', 'Blocked whatever the goal says.'], ['ask', 'Ask first', 'Always waits for your answer.'], ['allow', 'Allow', 'Never asked about.']];

async function permissions() {
  const cfg = state.info?.config || {};
  const cap = locks().mode_max;
  const over = (k) => cap && MODE_KEYS.indexOf(k) > MODE_KEYS.indexOf(cap);
  const lockRows = Object.entries(locks()).map(([k, v]) => LOCK_WORDS[k]?.(v)).filter(Boolean);
  if (lockRows.length) el.page.append(section(ORG, h('ul', { class: 'org-locks' }, lockRows.map((t) => h('li', { class: 'muted' }, t)))));
  const radios = h('div', { class: 'radios', role: 'radiogroup', 'aria-label': 'Mode' }, MODE_INFO.map(([k, t, d]) =>
    h('label', { class: `radio${over(k) ? ' locked' : ''}`, title: over(k) ? ORG : null }, h('input', { type: 'radio', name: 'mode', value: k, checked: cfg.mode === k, disabled: over(k) }),
      h('span', null, h('span', { class: 'radio-title' }, t), h('span', { class: 'small muted' }, d)))));
  el.page.append(section('Mode', radios, cap ? orgNote() : null, h('div', { class: 'row' }, button('Save mode', () => {
    const v = radios.querySelector('input:checked')?.value; if (v) saveSettings({ mode: v }, 'Mode');
  }, { kind: 'primary' }))));
  freeMode();
  const rules = h('div', null, skeleton(4));
  el.page.append(section('Rules', h('p', { class: 'small muted' }, 'One rule per line, as kind: pattern — for example “site: *.bank.*” or “shell: Remove-Item *”. Never allow wins over the others.'), rules));
  let policy;
  try { policy = await get('/api/policy'); }
  catch (e) { return clear(rules, errorBox(`The rules could not be loaded. ${e.message}`, () => render())); }
  const editors = {};
  clear(rules, h('div', { class: 'rule-lists' }, LISTS.map(([k, t, d]) => {
    editors[k] = ruleList(policy[k] || [], t);
    return h('div', { class: 'rule-list' }, h('h3', null, t), h('p', { class: 'small muted' }, d), editors[k].root);
  })), h('div', { class: 'row' }, button('Save rules', async () => {
    const body = {}; for (const k of Object.keys(editors)) body[k] = editors[k].values();
    try { await put('/api/policy', body); toast('Rules saved.'); } catch (e) { fail(e); }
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
  const slot = h('div', null, skeleton(2));
  el.page.append(section('Free mode', slot));
  let p;
  try { p = (await get('/api/policy')).free; }
  catch (e) { return clear(slot, errorBox(`Free mode could not be loaded. ${e.message}`, () => render())); }
  if (!p) return clear(slot, h('p', { class: 'small muted' }, 'This version of cuse has no free mode.'));
  const org = locks().free_mode === false;
  const save = async (body, what) => {
    try { await put('/api/policy/free', body); toast(`${what} saved.`); render(); } catch (e) { fail(e); }
  };
  const sw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: p.on, disabled: org || p.by === 'CUSE_FREE',
    'aria-label': 'Free mode', onchange: (ev) => save({ on: ev.target.checked }, 'Free mode') });
  const rows = Object.entries(p.defences || {}).map(([name, on]) => {
    const [label, hint] = DEFENCE_TEXT[name] || [name, ''];
    const box = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: on, 'aria-label': label,
      onchange: (ev) => save({ defences: { [name]: ev.target.checked } }, label) });
    return field(label, box, on ? hint : 'Off: a web page can give the agent orders.');
  });
  clear(slot,
    field('Free mode', sw, p.on
      ? `On (${p.by}). Every rule is allow unless policy.toml sets it by hand; unattended runs say yes. Secrets stay held, saved logins are never read, blocked sites stay blocked.`
      : (p.refused || 'Off. On: purchases, messages, deletes, installs and the rest go ahead without asking, and each is written in the run log.')),
    org ? orgNote() : null,
    p.by === 'CUSE_FREE' ? h('p', { class: 'small muted' }, 'Set by CUSE_FREE=1 in .env; remove it there to turn free mode off.') : null,
    (p.relaxed || []).length ? h('p', { class: 'small muted' }, `Relaxed now: ${p.relaxed.join(', ')}.`) : null,
    ...rows);
}

function ruleList(items, label) {
  const list = h('ul', { class: 'rules' });
  const add = (v = '', focus = false) => {
    const input = h('input', { class: 'input mono', type: 'text', value: v, spellcheck: 'false', 'aria-label': `${label} rule` });
    const li = h('li', null, input, iconButton('x', `Remove rule ${v}`, (ev) => { if (byHand(ev.currentTarget)) li.remove(); }));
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
  const cost = h('input', { class: 'input num', type: 'number', min: '0.01', step: '0.01', placeholder: 'No limit', value: lim.cost > 0 && lim.limit_by !== 'tokens' ? String(lim.cost) : '', 'aria-label': 'Cost per run in dollars', disabled: !knows });
  const costRow = h('div', { class: 'limit-row' }, h('div', null, h('div', null, 'Cost per run ($)'),
    h('div', { class: 'small muted' }, knows ? 'Stops at this spend or at the token limit, whichever comes first.' : 'A cost limit needs a newer cuse server.')), cost);
  const rows = LIMITS.map(([k, t, d, scale]) => {
    const off = OPTIONAL.has(k);
    inputs[k] = h('input', { class: 'input num', type: 'number', min: '1', value: lim[k] > 0 ? String(Math.round(lim[k] / scale)) : '', placeholder: off ? 'No limit' : '', 'aria-label': t });
    return h('div', { class: 'limit-row', dataset: { k } }, h('div', null, h('div', null, t), h('div', { class: 'small muted' }, d)), inputs[k]);
  });
  rows.splice(LIMITS.findIndex(([k]) => k === 'tokens') + 1, 0, costRow);
  return h('div', { class: 'run-budget' }, h('div', { class: 'limits' }, rows), h('div', { class: 'row' }, button('Save run budget', () => {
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
const limitsUi = { open: new Set(), query: '', dirty: false, all: false, changedOnly: false };      // kept while Settings stays open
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
  limitsUi.dirty = false;
  const slot = h('div', null, skeleton(10));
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
    limitsUi.dirty = n > 0;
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
// and the key that takes over or hands back. A bad key comes back as the server's 400 text.
function desktopSection(cfg) {
  const desk = cfg.desktop || {};
  const on = h('input', { type: 'checkbox', checked: desk.handover === 'on' });
  const key = h('input', { class: 'input mono', type: 'text', value: desk.handover_key || 'alt+x', 'aria-label': 'Hand-over key', spellcheck: 'false' });
  const own = h('input', { type: 'checkbox', checked: desk.own === 'on' });
  const note = h('p', { class: 'small muted' });
  get('/api/handover').then((hv) => {
    if (hv.on && hv.registered === false) { note.className = 'small warn-text'; note.textContent = 'Another program owns this key, so it does not reach cuse. Pick another key, or use the Take over button on the run.'; }
  }).catch(() => {});
  return section('Desktop',
    h('label', { class: 'check' }, on, h('span', null, 'Pause when I use the mouse or keyboard')),
    field('Key to take over and hand back', key, 'For example alt+x. While cuse works, this key pauses it; press it again to hand back.'),
    note,
    h('label', { class: 'check' }, own, h('span', null, 'Work in apps on cuse’s own desktop (off your screen)')),
    h('p', { class: 'small muted' }, 'Apps open on a hidden desktop; buttons drawn by some apps can’t be clicked there. Store apps open on yours.'),
    h('div', { class: 'row' }, button('Save desktop', () => saveSettings({ desktop: { handover: on.checked ? 'on' : 'off', handover_key: key.value.trim(), own: own.checked ? 'on' : 'off' } }, 'Desktop'), { kind: 'primary' })));
}

// Bot checks (docs/designs/captcha.md): one switch, saved at once, for every task from now on.
function botChecksSection(cfg) {
  // The public edition has no solving (public-export.md): no switch at all.
  if (state.info?.editions?.bot_checks === false) return document.createDocumentFragment();
  const org = (state.info?.locks || {}).bot_checks === false;
  const sw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: !org && Number(cfg.limits?.bot_checks || 0) !== 0, disabled: org,
    onchange: (ev) => saveSettings({ limits: { bot_checks: ev.target.checked ? 1 : 0 } }, 'Bot checks') });
  return section('Bot checks',
    h('label', { class: 'check' }, sw, h('span', null, 'Solve CAPTCHAs and bot checks in every task')),
    h('p', { class: 'small muted' }, org ? 'Set by your organization: bot checks are not solved by the agent.'
      : 'Every kind, in the hidden browser and in sub-agents too. You are asked only for one-time codes, e-mail checks, payments and sign-ins not saved in Settings › Sign-ins. Sites use these checks to keep automation out: solving them may break their terms or get your account blocked.'));
}

// The browser pane (docs/designs/browser-pane.md): on unless [browser] pane is false.
function browserPaneSection(cfg) {
  const v = cfg.browser?.pane;
  const isOn = !(v === false || v === 0 || ['off', 'false', 'no', '0'].includes(String(v ?? '').toLowerCase()));
  const sw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: isOn,
    onchange: (ev) => saveSettings({ browser: { pane: ev.target.checked } }, 'Browser pane') });
  return section('Browser pane',
    h('label', { class: 'check' }, sw, h('span', null, 'Show the hidden browser in the app')),
    h('p', { class: 'small muted' }, 'When a task works in the hidden or isolated browser, the Screen module shows its tab live, and Take over lets you click and type in it while the task waits. Your own browser is never shown there.'));
}

function workspace() {
  const cfg = state.info?.config || {};
  const use = createSelect('Default browser context', BROWSERS, cfg.browser?.use || 'own');
  const workdir = state.info?.workdir || '—';
  el.page.append(
    section('Default browser', field('Browser context', use, 'Visible uses a separate browser window. Your current browser is experimental because it can contain personal tabs.'),
      h('div', { class: 'row' }, button('Save browser default', () => saveSettings({ browser: { use: use.value } }, 'Browser default'), { kind: 'primary' }))),
    section('Workspace', h('div', { class: 'details' },
      h('div', { class: 'drow' }, h('dt', null, 'Default working folder'), h('dd', { class: 'mono wrap' }, workdir, workdir !== '—' ? button('Show in Explorer', () => post('/api/reveal', { path: workdir }).catch(fail), { kind: 'link' }) : null)),
      h('div', { class: 'drow' }, h('dt', null, 'Project organization'), h('dd', null, 'Pins and the unsent task draft are kept on this device only.'))),
    ),
    desktopSection(cfg),
    botChecksSection(cfg),
    browserPaneSection(cfg),
    section('Diagnostics', h('p', { class: 'small muted' }, 'The checks of cuse doctor: keys, each role’s model, the browser, Ollama, the home folder and the versions. Nothing is changed.'),
      h('div', { class: 'row' }, button('Run diagnostics', () => openDiagnostics(), { kind: 'quiet', icon: 'spark' }))));
}

// --- Appearance ---

function appearance() {
  const choices = [
    ['system', 'Use system setting', 'Light or dark, following Windows'],
    ['light', 'Light', 'Cream surfaces, ink text'],
    ['dark', 'Dark', 'Warm near-black surfaces, cream text'],
  ];
  const picker = h('div', { class: 'theme-cards', role: 'radiogroup', 'aria-label': 'Theme' }, choices.map(([value, title, detail]) =>
    h('button', {
      class: `theme-card${state.theme === value ? ' on' : ''}`, type: 'button', role: 'radio', 'data-theme-value': value,
      'aria-checked': String(state.theme === value), onclick: () => { setTheme(value); render(); },
    }, h('span', { class: 'theme-swatch', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')),
    h('span', { class: 'theme-copy' }, h('strong', null, title), h('span', { class: 'small muted' }, detail)))));
  el.page.append(section('Colour theme',
    h('p', { class: 'muted' }, 'Light, dark, or follow Windows. Your choice is saved on this device.'),
    picker),
  section('Style',
    h('p', { class: 'muted' }, 'How panels are set apart. Saved on this device.'),
    h('div', { class: 'theme-cards frame-cards', role: 'radiogroup', 'aria-label': 'Style' }, [
      ['frames', 'Frames', 'Thin rounded frames, as on the website'],
      ['steps', 'Steps', 'Panels on slightly lighter surfaces, no outlines'],
    ].map(([value, title, detail]) => h('button', {
      class: `theme-card${state.frame === value ? ' on' : ''}`, type: 'button', role: 'radio', 'data-frame-value': value,
      'aria-checked': String(state.frame === value), onclick: () => { setFrame(value); render(); },
    }, h('span', { class: 'frame-swatch', 'aria-hidden': 'true' }, h('i'), h('i')),
    h('span', { class: 'theme-copy' }, h('strong', null, title), h('span', { class: 'small muted' }, detail)))))),
  section('Layout',
    h('p', { class: 'muted' }, 'Where your tasks live: a list down the left, or tabs across the top. Saved on this device.'),
    h('div', { class: 'theme-cards frame-cards', role: 'radiogroup', 'aria-label': 'Layout' }, [
      ['sidebar', 'Sidebar', 'Tasks in a list on the left'],
      ['rail', 'Rail', 'Tasks as tabs on top, a large title, steps on a line'],
    ].map(([value, title, detail]) => h('button', {
      class: `theme-card${state.layout === value ? ' on' : ''}`, type: 'button', role: 'radio', 'data-layout-value': value,
      'aria-checked': String(state.layout === value), onclick: () => { setLayout(value); render(); },
    }, h('span', { class: 'frame-swatch', 'aria-hidden': 'true' }, h('i'), h('i')),
    h('span', { class: 'theme-copy' }, h('strong', null, title), h('span', { class: 'small muted' }, detail)))))),
  section('Prompt glyph',
    h('p', { class: 'muted' }, 'The mark before your words in a conversation and in the box you type in. Saved on this device.'),
    h('div', { class: 'glyph-pick', role: 'radiogroup', 'aria-label': 'Prompt glyph' }, GLYPHS.map(([value, label]) =>
      h('button', {
        class: `glyph-opt${state.glyph === value ? ' on' : ''}`, type: 'button', role: 'radio', 'data-glyph-value': value,
        'aria-checked': String(state.glyph === value), 'aria-label': value === 'none' ? 'No glyph' : `Glyph ${label}`,
        onclick: () => { setGlyph(value); render(); },
      }, h('span', { class: value === 'none' ? '' : 'mono' }, label))))),
  section('Motion', h('label', { class: 'check' },
    h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: !!state.reduceMotion, onchange: (ev) => setReduceMotion(ev.target.checked) }),
    h('span', null, 'Reduce motion')),
    h('p', { class: 'small muted' }, 'Turns off transitions and animations. They are also off when Windows is set to show fewer animations. Saved on this device.')));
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
      try { await put('/api/memory', { content: ta.value }); toast('Memory saved.'); } catch (e) { fail(e); }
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
        try {
          await post(`/api/skills/proposals/${enc(p.name)}/keep`, { body: edit.hidden ? null : edit.value, replace });
          toast(`Skill “${p.name}” kept.`); render();
        } catch (e) {
          if (!replace && /already exists/.test(e.message || '') && confirm(`A skill “${p.name}” exists. Replace it?`)) return keep(true);
          fail(e);
        }
      };
      const from = p.from_session
        ? h('button', { class: 'btn quiet small', type: 'button', onclick: () => set({ current: p.from_session, view: 'run' }) }, `From run ${p.from_session}`)
        : null;
      return h('li', { class: 'skill' },
        h('div', { class: 'skill-text' }, h('div', { class: 'mono' }, p.name), h('div', { class: 'small muted' }, p.description || ''),
          h('div', { class: 'small muted' }, p.proposed ? `Proposed ${p.proposed}` : ''), from, text, edit),
        editBtn,
        button('Keep', () => keep(false), { kind: 'primary small' }),
        button('Discard', async () => {
          try { await del(`/api/skills/proposals/${enc(p.name)}`); toast(`Proposed skill “${p.name}” discarded.`); render(); } catch (e) { fail(e); }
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
  clear(slot, h('div', { class: 'skill-edit' },
    field('Name', name), field('Description', desc), field('Instructions', body),
    h('div', { class: 'row' },
      button('Back to skills', render, { kind: 'quiet' }),
      edit ? button('Save skill', async () => {
        const n = name.value.trim();
        if (!/^[\w.-]+$/.test(n)) return toast('Name the skill with letters, numbers, dots or dashes.', 'error');
        try { await put(`/api/skills/${enc(n)}`, { description: desc.value, body: body.value }); toast(`Skill “${n}” saved.`); render(); } catch (e) { fail(e); }
      }, { kind: 'primary' }) : null)));
}

// --- About ---

function about() {
  const i = state.info || {};
  const keys = [['Ctrl+N', 'New task'], ['Ctrl+K', 'Command palette'], ['Ctrl+Shift+H', 'Open Harness'], ['Ctrl+F', 'Search runs'], ['Ctrl+B', 'Show or hide runs'], ['Ctrl+I', 'Show or hide the inspector'],
    ['Ctrl+Enter', 'Start a task or send a note'], ['Ctrl+.', 'Put the screen on the stage'], ['Ctrl+Shift+.', 'Stop the run'], ['1 to 4', 'Answer a permission request'], ['Esc', 'Close a sheet or go back']];
  el.page.append(
    section('', h('dl', { class: 'details' },
      h('div', { class: 'drow' }, h('dt', null, 'Version'), h('dd', { class: 'mono' }, i.version || '—')),
      h('div', { class: 'drow' }, h('dt', null, 'Data folder'), h('dd', { class: 'mono wrap' }, i.home || '—')),
      h('div', { class: 'drow' }, h('dt', null, 'Default working folder'), h('dd', { class: 'mono wrap' }, i.workdir || '—')))),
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
    save.disabled = true; err.hidden = true;
    try {
      await post('/api/sign_ins', { site: site.value.trim(), user: user.value, password: pass.value, code: code.value, subdomains: subs.checked });
      pass.value = code.value = ''; toast('Sign-in saved'); render();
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
    save.disabled = true; err.hidden = true;
    const body = { on: on.checked, via, port: Number(port.value) };
    if (via === 'tailscale') Object.assign(body, { bind: bind.value.trim(), url: url.value.trim() });
    if (via === 'named') Object.assign(body, { tunnel_host: host.value.trim(), tunnel_token: token.value.trim() });
    if (on.checked && via !== 'tailscale') toast('Starting the tunnel…');
    try { await put('/api/devices/remote', body); token.value = ''; toast('Remote access saved'); reload(); }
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
  const pendingSlot = h('div');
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
  const list = data.devices.length ? h('div', { class: 'signin-list' }, data.devices.map((d) => deviceRow(d, data.kinds, reload)))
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
    save.disabled = true; err.hidden = true;
    try { await put('/api/devices/app', { relay: relay.value.trim(), on: on.checked }); toast('Phone app saved'); reload(); }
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
  const pendingSlot = h('div');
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
        if (!document.contains(pendingSlot)) { stop(); return; }
        tick();
        try { const d = await get('/api/devices'); drawPending(d.pending); if (left < -130) stop(); } catch { /* keep trying */ }
      }, 1000);
    } catch (x) { fail(x); }
  }, { kind: 'primary', disabled: !a.on || !a.relay });
  // The status line follows the connection while the page is open.
  const watch = setInterval(async () => {
    if (!document.contains(statusLine)) { clearInterval(watch); return; }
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
  const pw = h('input', { class: 'input', type: 'password', autocomplete: 'new-password', placeholder: 'New phone password (8 or more)', 'aria-label': `Phone password for ${d.name}` });
  const kindBoxes = kinds.map((k) => h('label', { class: 'check small' },
    h('input', { type: 'checkbox', checked: d.kinds[k] !== false, onchange: (ev) => act(() => put(`/api/devices/${enc(d.id)}`, { kinds: { [k]: ev.target.checked } }), 'Saved')() }),
    h('span', null, k)));
  const seen = d.last_seen ? new Date(d.last_seen * 1000).toLocaleString() : 'never';
  return h('div', { class: 'device-card' },
    h('div', { class: 'row' }, h('b', null, d.name), d.locked ? h('span', { class: 'strip-badge' }, `Shut out until ${new Date(d.locked_until * 1000).toLocaleTimeString()}: boxes that did not open`) : null,
      h('span', { class: 'small muted' }, `Last seen ${seen}`), h('span', { class: 'small muted mono' }, d.fingerprint)),
    field('Level', segmented(`Level of ${d.name}`, APP_LEVEL_WORDS, d.level,
      (v) => act(() => put(`/api/devices/${enc(d.id)}`, { level: v }), 'Level saved')()), LEVEL_HINT + ' ' + FULL_HINT),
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
    save.disabled = true; err.hidden = true;
    const body = { on: on.checked, level };
    if (owner.value.trim()) body.owner = owner.value.trim();
    if (token.value.trim()) body.token = token.value.trim();
    try { await put('/api/channels/telegram', body); token.value = ''; toast('Telegram saved'); reload(); }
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
      try { const { installed } = await post('/api/plugins', { defaults: names }); toast(`Added ${installed.join(', ') || 'nothing new'}.`); render(); }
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

async function connections() {
  const servers = h('div', null, skeleton(2));
  const hooks = h('div', null, skeleton(2));
  el.page.append(
    h('p', { class: 'small muted' }, 'MCP servers and hooks are edited in cuse.toml in the data folder; this page only shows them.'),
    section('MCP servers', servers), section('Hooks', hooks));
  // One chip per server: running, idle (stopped for idling, starts again on use), failed (off
  // until the next run) or error; then version, tools, restarts and what is held for approval.
  const chipOf = (s) => (s.failed ? ['failed', 'Failed'] : s.state === 'failed' ? ['error', 'Error'] : s.idle ? ['idle', 'Idle'] : s.state === 'running' ? ['running', 'Running'] : ['idle', 'Not started yet']);
  get('/api/mcp').then(({ servers: rows }) => clear(servers, rows.length ? h('dl', { class: 'details' }, rows.map((s) =>
    h('div', { class: 'drow' }, h('dt', { class: 'mono' }, s.name), h('dd', null,
      h('div', { class: 'mcp-line' }, h('span', { class: `chip-state st-${chipOf(s)[0]}` }, chipOf(s)[1]),
        s.version ? h('span', { class: 'small muted mono' }, `v${s.version}`) : null,
        h('span', { class: 'small muted' }, `${s.tools.length} tool${s.tools.length === 1 ? '' : 's'}`),
        s.restarts ? h('span', { class: 'small muted' }, `${s.restarts} restart${s.restarts === 1 ? '' : 's'} this run`) : null),
      s.failed ? h('div', { class: 'small error-text wrap' }, `Off until the next run: ${s.failed}`) : null,
      s.held?.length ? h('div', { class: 'small warn-text wrap' }, `${s.held.length} held: ${s.held.join(', ')} — run `, h('code', null, `cuse mcp approve ${s.name}`)) : null,
      s.command ? h('div', { class: 'mono small muted wrap' }, s.command) : null,
      s.error ? h('div', { class: 'small error-text wrap' }, s.error) : null,
      s.tools.length ? h('div', { class: 'mono small muted wrap' }, s.tools.join(', ')) : null))))
    : h('p', { class: 'empty' }, 'No MCP servers. Add one as [mcp.<name>] in cuse.toml.')))
    .catch((e) => clear(servers, errorBox(`The servers could not be loaded. ${e.message}`, () => render())));
  get('/api/hooks').then(({ hooks: rows }) => clear(hooks, rows.length ? h('dl', { class: 'details' }, rows.map((k) =>
    h('div', { class: 'drow' }, h('dt', null, String(k.on ?? '—')), h('dd', null,
      h('div', { class: 'mono wrap' }, String(k.run ?? '')),
      h('div', { class: 'small muted' }, [k.match ? `matches ${k.match}` : 'every tool', k.timeout ? `${k.timeout} s at most` : ''].filter(Boolean).join(' · '))))))
    : h('p', { class: 'empty' }, 'No hooks. Add one as [[hooks]] in cuse.toml.')))
    .catch((e) => clear(hooks, errorBox(`The hooks could not be loaded. ${e.message}`, () => render())));
}
