// Centred sheets: New task, first run, the command palette. One at a time.
import { h, clear, button, iconButton, statusDot, STATUS, shortDate } from '../dom.js';
import { icon } from '../icons.js';
import { state, set, MODES } from '../store.js';
import { get, post, put, enc } from '../api.js';
import { startTask, openSettings, openHarness, togglePanel, setTheme, toast, refreshInfo } from '../app.js';
import { stopCurrent, exportRun } from './run.js';
import { focusSearch } from './sessions.js';

let open = null;   // { root, close }

export const sheetOpen = () => !!open;

export function closeSheet() { open?.close(); }

function sheet({ title, label, cls = '', body, wide = false, onClose }) {
  closeSheet();
  const before = document.activeElement;
  const box = h('div', { class: `sheet ${cls}${wide ? ' wide' : ''}`, role: 'dialog', 'aria-modal': 'true', 'aria-label': label || title },
    title ? h('div', { class: 'sheet-head' }, h('h2', null, title), iconButton('x', 'Close (Esc)', () => close())) : null,
    body);
  const scrim = h('div', { class: 'scrim', onmousedown: (ev) => { if (ev.target === scrim) close(); } }, box);
  scrim.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(); }
    if (ev.key === 'Tab') trap(ev, box);
  });
  document.getElementById('layer').append(scrim);
  document.getElementById('app').setAttribute('inert', '');
  function close() {
    if (!open || open.root !== scrim) return;
    open = null;
    // Played out only when motion is on (the stylesheet turns the animation off otherwise).
    const still = document.documentElement.classList.contains('reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (still) scrim.remove();
    else { scrim.classList.add('closing'); scrim.style.pointerEvents = 'none'; setTimeout(() => scrim.remove(), 150); }
    document.getElementById('app').removeAttribute('inert');
    onClose?.();
    if (before && document.contains(before)) before.focus();
  }
  open = { root: scrim, close };
  setTimeout(() => (box.querySelector('[autofocus]') || box.querySelector('.sheet-body input:not([disabled]), .sheet-body textarea, .sheet-body select')
    || box.querySelector('input,textarea,select,button'))?.focus(), 0);
  return { box, close };
}

function trap(ev, box) {
  const f = [...box.querySelectorAll('button,input,textarea,select,[tabindex]:not([tabindex="-1"])')].filter((x) => !x.disabled && x.offsetParent);
  if (!f.length) return;
  const first = f[0], last = f[f.length - 1];
  if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
}

// --- New task ---

const TOOLSETS = { core: 'Core', browser: 'Browser', app: 'Apps', shell: 'Shell', files: 'Files', web: 'Web', system: 'System', agents: 'Sub-agents', memory: 'Memory' };

// The unsent goal is kept on this device; storage may be off, so neither call may throw.
function readDraft() { try { return localStorage.getItem('cuse.task-draft') || ''; } catch { return ''; } }
function writeDraft(text) {
  try { text ? localStorage.setItem('cuse.task-draft', text) : localStorage.removeItem('cuse.task-draft'); } catch { /* storage is off */ }
}

export function openNewTask(goal = '') {
  const cfg = state.info?.config || {};
  const models = [...new Set(Object.values(cfg.models || {}).flat())];
  const draft = goal || readDraft();
  const goalEl = h('textarea', { class: 'input goal-input', rows: 4, placeholder: 'For example: find the cheapest flight from Leeds to Lisbon next Friday and write the options to flights.txt', 'aria-label': 'Goal', autofocus: true }, draft);
  goalEl.value = draft;
  const mode = select('Mode', MODES.map(([k, t]) => [k, t]), cfg.mode || 'ask');
  const folder = h('input', { class: 'input', type: 'text', value: state.info?.workdir || '', 'aria-label': 'Working folder', spellcheck: 'false' });
  const model = select('Model', [['', `Default${cfg.models?.driver?.[0] ? ` (${cfg.models.driver[0]})` : ''}`], ...models.map((m) => [m, m])], '');
  const effort = select('Effort', [['', 'Default'], ['off', 'Off'], ['low', 'Low'], ['medium', 'Medium'], ['high', 'High']], '');
  const browserUse = cfg.browser?.use || 'own';
  const browser = select('Browser', [['headless', 'Hidden browser'], ['own', 'Separate visible browser'], ['everyday', 'Your current browser (experimental)']], browserUse);
  const on = new Set(cfg.toolsets || Object.keys(TOOLSETS));
  const chips = h('div', { class: 'chips', role: 'group', 'aria-label': 'Tool sets' }, Object.entries(TOOLSETS).map(([k, label]) =>
    h('label', { class: 'chip' }, h('input', { type: 'checkbox', checked: on.has(k), value: k, disabled: k === 'core' }), h('span', null, label))));
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const startBtn = button('Start task', () => go(), { kind: 'primary' });
  const go = async () => {
    const text = goalEl.value.trim();
    if (!text) { err.textContent = 'Write what the PC should do first.'; err.hidden = false; goalEl.focus(); return; }
    startBtn.disabled = true;
    try {
      await startTask({
        goal: text, mode: mode.value, workdir: folder.value.trim() || undefined, driver: model.value || undefined,
        effort: effort.value || undefined,
        browser: browser.value, toolsets: [...chips.querySelectorAll('input:checked')].map((x) => x.value),
      });
      writeDraft(null);
      s.close();
    } catch (e) { err.textContent = e.message; err.hidden = false; startBtn.disabled = false; }
  };
  goalEl.addEventListener('input', () => writeDraft(goalEl.value));
  goalEl.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); go(); } });
  const folderField = h('label', { class: 'field grow' },
    h('span', { class: 'field-label' }, 'Working folder'),
    h('span', { class: 'field-inline' }, folder, button('Browse', (ev) => pickFolder(folder, ev.currentTarget), { kind: 'quiet small', icon: 'folder' })));
  const browserHint = h('p', { class: 'small muted browser-note' },
    browserUse === 'everyday'
      ? 'Your current browser is selected. It is experimental: use a separate browser for safer task isolation.'
      : 'A separate visible browser keeps the task easy to supervise; hidden mode is best for unattended evaluation.');
  const s = sheet({
    title: 'New task', wide: true, body: h('div', { class: 'sheet-body' },
      goalEl,
      h('div', { class: 'choices' },
        field('Mode', mode), field('Model', model), field('Effort', effort), field('Browser', browser),
        folderField, browserHint),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, 'Tool sets'), chips),
      err,
      h('div', { class: 'sheet-foot' }, h('span', { class: 'small muted' }, 'Ctrl+Enter to start'), h('span', { class: 'spacer' }),
        button('Cancel', () => s.close(), { kind: 'quiet' }), startBtn)),
  });
}

// The native folder dialog opens from the server process (POST /api/pick-folder).
async function pickFolder(input, btn) {
  btn.disabled = true;
  try {
    const { path } = await post('/api/pick-folder', { start: input.value.trim() });
    if (path) input.value = path;
  } catch (e) { toast(e.message, 'error'); }
  finally { btn.disabled = false; }
}

// --- Preview: a file of a run, text in monospace or a picture ---

export async function openPreview(sid, path) {
  const name = path.split(/[\\/]/).pop();
  const body = h('div', { class: 'sheet-body preview-body' }, h('p', { class: 'muted' }, 'Loading…'));
  sheet({ title: name, label: `Preview of ${name}`, wide: true, cls: 'preview-sheet', body });
  try {
    const f = await get(`/api/sessions/${enc(sid)}/file?path=${enc(path)}`);
    clear(body,
      h('p', { class: 'small muted mono wrap' }, f.path),
      f.image ? h('img', { class: 'preview-image', src: f.content, alt: name })
        : h('pre', { class: 'mono code preview-text' }, f.content || '(empty file)'),
      f.truncated ? h('p', { class: 'small muted' }, `Only the first 200 KB of ${Math.round(f.size / 1024)} KB is shown.`) : null);
  } catch (e) { clear(body, h('p', { class: 'error-text', role: 'alert' }, e.message)); }
}

// --- A question before something that cannot be taken back ---

export function confirmSheet({ title, lines, confirm, onConfirm, danger = false }) {
  const go = button(confirm, async () => {
    go.disabled = true;
    try { await onConfirm(); s.close(); } catch (e) { err.textContent = e.message; err.hidden = false; go.disabled = false; }
  }, { kind: danger ? 'primary deny' : 'primary', autofocus: true });
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const s = sheet({
    title, body: h('div', { class: 'sheet-body' }, lines.map((t) => h('p', null, t)), err,
      h('div', { class: 'sheet-foot' }, h('span', { class: 'spacer' }), button('Cancel', () => s.close(), { kind: 'quiet' }), go)),
  });
  return s;
}

// --- Diagnostics: the checks of `cuse doctor` ---

export async function openDiagnostics() {
  const body = h('div', { class: 'sheet-body' }, h('p', { class: 'muted' }, 'Running the checks…'));
  sheet({ title: 'Diagnostics', wide: true, body });
  try {
    const { rows } = await get('/api/doctor');
    clear(body, h('dl', { class: 'details doctor' }, rows.map((r) => h('div', { class: 'drow' },
      h('dt', null, h('span', { class: `doctor-mark ${r.ok === true ? 'ok' : r.ok === false ? 'bad' : 'none'}`, role: 'img', 'aria-label': r.ok === true ? 'Fine' : r.ok === false ? 'Problem' : 'Not set up' }, icon(r.ok === true ? 'check' : r.ok === false ? 'alert' : 'dot')), r.what),
      h('dd', { class: 'mono wrap small' }, r.detail || '')))));
  } catch (e) { clear(body, h('p', { class: 'error-text', role: 'alert' }, e.message)); }
}

function select(label, options, value) {
  return h('select', { class: 'input', 'aria-label': label }, options.map(([v, t]) => h('option', { value: v, selected: v === value }, t)));
}
const field = (label, control) => h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), control);

// --- First run ---

export function openFirstRun() {
  const providers = state.info?.providers || [];
  const hosted = providers.filter((p) => p.needs_key ?? p.kind !== 'ollama');
  const local = providers.find((p) => p.kind === 'ollama');
  let kind = hosted.length ? 'hosted' : 'local';
  const seg = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': 'Kind of model' });
  const pane = h('div', { class: 'fr-pane' });
  const status = h('div', { class: 'test-result', role: 'status' });
  const done = button('Start using the app', () => s.close(), { kind: 'primary', hidden: true });

  const draw = () => {
    clear(seg, [['hosted', 'A hosted model (key)'], ['local', 'A local model (Ollama)']].map(([k, t]) =>
      h('button', { type: 'button', role: 'radio', 'aria-checked': String(kind === k), class: `seg${kind === k ? ' on' : ''}`, onclick: () => { kind = k; draw(); } }, t)));
    clear(status);
    if (kind === 'hosted') {
      const prov = h('select', { class: 'input', 'aria-label': 'Provider' }, hosted.map((p) => h('option', { value: p.name }, `${p.name} — ${p.url}`)));
      const key = h('input', { class: 'input', type: 'password', autocomplete: 'off', spellcheck: 'false', placeholder: 'Paste the API key', 'aria-label': 'API key' });
      const go = button('Save and test', async (ev) => {
        if (!key.value.trim()) { showResult(status, { ok: false, detail: 'Paste a key first.' }); key.focus(); return; }
        ev.currentTarget.disabled = true;
        showResult(status, null);
        try {
          await put(`/api/keys/${enc(prov.value)}`, { key: key.value.trim() });
          key.value = '';
          const r = await post(`/api/providers/${enc(prov.value)}/test`);
          showResult(status, r);
          if (r.ok) { done.hidden = false; refreshInfo(); }
        } catch (e) { showResult(status, { ok: false, detail: e.message }); }
        ev.currentTarget.disabled = false;
      }, { kind: 'primary' });
      clear(pane, field('Provider', prov), field('Key', key), h('p', { class: 'small muted' }, 'The key is stored encrypted for your Windows account and never shown again.'), h('div', { class: 'row' }, go));
    } else {
      const url = h('input', { class: 'input mono', type: 'text', value: local?.url || 'http://127.0.0.1:11434', 'aria-label': 'Ollama address', spellcheck: 'false' });
      const go = button('Test', async (ev) => {
        ev.currentTarget.disabled = true; showResult(status, null);
        const name = local?.name || 'ollama';
        try {
          await put('/api/settings', { providers: { [name]: { kind: 'ollama', url: url.value.trim() } } });
          const r = await post(`/api/providers/${enc(name)}/test`);
          showResult(status, r);
          if (r.ok) { done.hidden = false; refreshInfo(); }
        }
        catch (e) { showResult(status, { ok: false, detail: e.message }); }
        ev.currentTarget.disabled = false;
      }, { kind: 'primary' });
      clear(pane, field('Ollama address', url), h('p', { class: 'small muted' }, 'Ollama must be running on this PC or your network.'), h('div', { class: 'row' }, go));
    }
  };
  draw();
  const s = sheet({
    title: 'Add a model', body: h('div', { class: 'sheet-body' },
      h('p', null, 'The app needs one model to work with. You can add more later in Settings.'),
      seg, pane, status, h('div', { class: 'sheet-foot' }, h('span', { class: 'spacer' }), done)),
  });
}

export function showResult(el, r) {
  if (!r) return clear(el, h('span', { class: 'muted' }, 'Testing…'));
  clear(el, h('span', { class: r.ok ? 'ok-text' : 'error-text' }, icon(r.ok ? 'check' : 'alert'),
    h('span', null, r.ok ? `Works. ${r.detail || ''}` : `Did not work. ${r.detail || ''}`)),
  r.seconds ? h('span', { class: 'muted small' }, ` ${r.seconds.toFixed(1)} s`) : null);
}

// --- Command palette ---

export function openPalette() {
  const actions = [
    ['New task', 'Ctrl N', () => openNewTask()],
    ['Open Harness', 'Ctrl Shift H', () => openHarness()],
    ['Search runs', 'Ctrl F', () => { if (!state.panels.left) togglePanel('left'); focusSearch(); }],
    ['Show or hide runs', 'Ctrl B', () => togglePanel('left')],
    ['Show or hide the inspector', 'Ctrl I', () => togglePanel('right')],
    ['Stop the run', 'Ctrl .', () => stopCurrent()],
    ['Duplicate current task', '', () => openNewTask(state.sessions.find((s) => s.id === state.current)?.goal || '')],
    ['Export current run (Markdown)', '', () => exportRun(state.current, 'md')],
    ['Run diagnostics', '', () => openDiagnostics()],
    ['Settings', '', () => openSettings()],
    ['Settings: models and keys', '', () => openSettings('models')],
    ['Settings: permissions', '', () => openSettings('permissions')],
    ['Theme: follow the system', '', () => setTheme('system')],
    ['Theme: light', '', () => setTheme('light')],
    ['Theme: dark', '', () => setTheme('dark')],
    ['Theme: rose light', '', () => setTheme('rose-light')],
    ['Theme: rose dark', '', () => setTheme('rose-dark')],
    ['Theme: pink dark', '', () => setTheme('pink-dark')],
    ['Theme: green dark', '', () => setTheme('green-dark')],
    ['Theme: green light', '', () => setTheme('green-light')],
    ['Theme: violet dark', '', () => setTheme('violet-dark')],
    ['Theme: amber dark', '', () => setTheme('amber-dark')],
    ['Theme: ocean light', '', () => setTheme('ocean-light')],
  ];
  const input = h('input', { class: 'palette-input', type: 'text', placeholder: 'Type a command or a run', 'aria-label': 'Command', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'palette-list', autofocus: true });
  const list = h('ul', { class: 'palette-list', id: 'palette-list', role: 'listbox', 'aria-label': 'Results' });
  let items = [], sel = 0;
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    const acts = actions.filter(([t]) => !q || t.toLowerCase().includes(q)).map(([t, k, fn]) => ({ t, k, fn, kind: 'action' }));
    const runs = state.sessions.filter((s) => !q || s.goal.toLowerCase().includes(q)).slice(0, q ? 20 : 6)
      .map((s) => ({ t: s.goal, k: shortDate(s.started), s, fn: () => set({ current: s.id, view: 'run' }), kind: 'run' }));
    items = [...acts, ...runs];
    sel = Math.min(sel, Math.max(0, items.length - 1));
    clear(list, items.length ? items.map((it, i) => h('li', {
      id: `pal-${i}`, role: 'option', 'aria-selected': String(i === sel), class: `pal-item${i === sel ? ' on' : ''}`,
      onmousemove: () => { if (sel !== i) { sel = i; mark(); } }, onclick: () => choose(i),
    }, it.kind === 'run' ? statusDot(it.s.status) : icon('chevronRight'), h('span', { class: 'ell' }, it.t), it.k ? h('span', { class: 'pal-key' }, it.k) : null))
      : h('li', { class: 'empty' }, 'Nothing matches.'));
    input.setAttribute('aria-activedescendant', items.length ? `pal-${sel}` : '');
  };
  const mark = () => list.querySelectorAll('.pal-item').forEach((li, i) => { li.classList.toggle('on', i === sel); li.setAttribute('aria-selected', String(i === sel)); if (i === sel) li.scrollIntoView({ block: 'nearest' }); });
  const choose = (i) => { const it = items[i]; if (!it) return; s.close(); it.fn(); };
  input.addEventListener('input', () => { sel = 0; draw(); });
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown') { ev.preventDefault(); sel = Math.min(items.length - 1, sel + 1); mark(); input.setAttribute('aria-activedescendant', `pal-${sel}`); }
    if (ev.key === 'ArrowUp') { ev.preventDefault(); sel = Math.max(0, sel - 1); mark(); input.setAttribute('aria-activedescendant', `pal-${sel}`); }
    if (ev.key === 'Enter') { ev.preventDefault(); choose(sel); }
  });
  draw();
  const s = sheet({ label: 'Command palette', cls: 'palette', body: h('div', null, h('div', { class: 'palette-top' }, icon('search'), input), list) });
}
