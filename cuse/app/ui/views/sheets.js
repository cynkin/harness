// Centred sheets: preview, confirm, diagnostics, first run, and the palette's frame. One at a time.
import { h, clear, button, iconButton, shortModel } from '../dom.js';
import { icon } from '../icons.js';
import { state } from '../store.js';
import { get, post, put, enc } from '../api.js';
import { toast, refreshInfo } from '../app.js';
import { createSelect } from '../ui/select.js';
import { openDrawer } from '../ui/drawer.js';
import { segmented } from '../ui/segmented.js';

let open = null;   // { root, close }

export const sheetOpen = () => !!open;

export function closeSheet() { open?.close(); }

export function sheet({ title, label, cls = '', body, wide = false, onClose }) {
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
  // A sheet with nothing to focus (Scheduled with no rows) takes focus itself, so Esc reaches it.
  box.tabIndex = -1;
  setTimeout(() => (box.querySelector('[autofocus]') || box.querySelector('.sheet-body input:not([disabled]), .sheet-body textarea, .sheet-body select')
    || box.querySelector('input,textarea,select,button') || box).focus(), 0);
  return { box, close };
}

function trap(ev, box) {
  const f = [...box.querySelectorAll('button,input,textarea,select,[tabindex]:not([tabindex="-1"])')].filter((x) => !x.disabled && x.offsetParent);
  if (!f.length) return;
  const first = f[0], last = f[f.length - 1];
  if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
}

// The native folder dialog opens from the server process (POST /api/pick-folder).
export async function pickFolder(input, btn) {
  btn.disabled = true;
  try {
    const { path } = await post('/api/pick-folder', { start: input.value.trim() });
    if (path) input.value = path;
  } catch (e) { toast(e.message, 'error'); }
  finally { btn.disabled = false; }
}

// --- A file of a run: the one door every place opens a file through (docs/designs/doc-viewer.md) ---

let viewer = null;
/** Who shows a file: fn(sid, path), the Document module. It answers false for one it cannot show now
 * (another task's, from Statistics), and that file opens in the drawer, as every file does in the old look. */
export function setViewer(fn) { viewer = fn; }

export async function openPreview(sid, path) {
  if (viewer && viewer(sid, path) !== false) return;
  const name = path.split(/[\\/]/).pop();
  // A drawer from the right, beside the Files tab it was opened from: the task stays in sight.
  const box = h('div', { class: 'dv-box' }), body = h('div', { class: 'preview-body' }, h('p', { class: 'small muted mono wrap' }, path), box);
  let ctl = null, closed = false;
  const drawer = openDrawer({ title: name, onClose: () => { closed = true; ctl?.destroy(); }, kicker: 'File preview', label: `Preview of ${name}`, body, width: Math.min(720, Math.round(innerWidth * 0.56)) });
  const { drawDoc } = await import('./docbody.js');
  if (closed) return;
  ctl = await drawDoc(box, sid, path, { scroller: drawer.body });
  if (closed) ctl?.destroy();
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

/** A select (ui/select.js): options are [value, label, consequence?]. */
export function select(label, options, value) {
  return createSelect(label, options, value);
}
export const field = (label, control) => h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), control);

// --- First run ---

const RUN_ROLES = ['driver', 'strong', 'helper', 'checker'];
const READS = 'What cuse reads for a task (pages, files, pictures of the screen)';
const STORED = 'Your runs are stored on this PC.';

/** What leaves this PC with a local model: nothing only when Ollama is here and the model is not a cloud one. */
function localPrivacy(address, model) {
  let host = '';
  try { host = new URL(address).hostname; } catch { /* half typed: claim nothing */ }
  if (/[:-]cloud$/.test(model)) return `This model runs on Ollama's own servers. ${READS} is sent there. ${STORED}`;
  if (host === 'localhost' || host === '[::1]' || /^127(\.\d+){3}$/.test(host)) return 'What cuse reads for a task and your runs stay on this PC, except for what a task itself does on the web.';
  return `${READS} is sent to ${host || 'that address'}. ${STORED}`;
}

export function openFirstRun() {
  const hosted = state.info?.first_choices || [];
  const local = (state.info?.providers || []).find((p) => p.kind === 'ollama');
  let kind = hosted.length ? 'hosted' : 'local';
  const seg = segmented('Kind of model', [['hosted', 'A hosted model (key)'], ['local', 'A local model (Ollama)']], kind, (k) => { kind = k; draw(); });
  const pane = h('div', { class: 'fr-pane' });
  const status = h('div', { class: 'test-result', role: 'status' });
  const done = button('Start using the app', () => s.close(), { kind: 'primary', hidden: true });

  // One attempt: the button waits, and the way into the app shows only once `work` says it is ready.
  const attempt = async (btn, work) => {
    btn.disabled = done.hidden = true;
    showResult(status, null);
    try {
      if (await work()) { done.hidden = false; refreshInfo(); }
    } catch (e) { showResult(status, { ok: false, detail: e.message }); }
    btn.disabled = false;
  };

  const drawHosted = () => {
    const prov = createSelect('Provider', hosted.map((c) => [c.name, c.label, c.url]), hosted[0]?.name);
    const chosen = () => hosted.find((c) => c.name === prov.value);
    const key = h('input', { class: 'input', type: 'password', autocomplete: 'off', spellcheck: 'false', placeholder: 'Paste the API key', 'aria-label': 'API key' });
    const about = h('p', { class: 'small muted' }), privacy = h('p', { class: 'small muted' });
    const describe = () => {
      const c = chosen();
      clear(status);
      clear(about, `Model: ${shortModel(`${c.name}:${c.model}`)}. Get a key at ${c.credit}`);
      clear(privacy, `${READS} is sent to ${c.label}. ${STORED}`);
    };
    prov.addEventListener('change', describe);
    const go = button('Save and test', (ev) => {
      const value = key.value.trim(), { name } = chosen();
      if (!value) { showResult(status, { ok: false, detail: 'Paste a key first.' }); key.focus(); return; }
      return attempt(ev.currentTarget, async () => {
        const { note } = await put(`/api/keys/${enc(name)}`, { key: value, setup: true });
        key.value = '';
        if (note) { clear(status, h('span', { class: 'warn-text' }, note)); return true; }
        const r = await post(`/api/providers/${enc(name)}/test`);
        showResult(status, r.ok ? r : { ...r, detail: `The key is saved, but the model did not answer. ${r.detail || ''}` });
        return r.ok;
      });
    }, { kind: 'primary' });
    clear(pane, field('Provider', prov), about, field('Key', key), privacy,
      h('p', { class: 'small muted' }, 'The key is stored encrypted for your Windows account and never shown again.'), h('div', { class: 'row' }, go));
    describe();
  };

  const drawLocal = () => {
    const name = local?.name || 'ollama';
    let pick = null, names = [];
    const url = h('input', { class: 'input mono', type: 'text', value: local?.url || 'http://127.0.0.1:11434', 'aria-label': 'Ollama address', spellcheck: 'false' });
    const models = h('div', { class: 'fr-pane', hidden: true }), privacy = h('p', { class: 'small muted' });
    const describe = () => clear(privacy, localPrivacy(url.value.trim(), pick?.value || ''));
    const save = (more) => put('/api/settings', { providers: { [name]: { kind: 'ollama', url: url.value.trim() } }, ...more });
    const test = () => post(`/api/providers/${enc(name)}/test`);
    url.addEventListener('input', () => { pick = null; models.hidden = true; describe(); });   // another address, other models
    const use = button('Use this model', (ev) => attempt(ev.currentTarget, async () => {
      await save({ models: Object.fromEntries(RUN_ROLES.map((r) => [r, [`${name}:${pick.value}`]])) });
      const r = await test();
      showResult(status, r);
      return r.ok;
    }), { kind: 'primary' });
    const find = button('Find models', (ev) => attempt(ev.currentTarget, async () => {
      await save();
      const r = await test();
      showResult(status, r);
      // Once a task model is an Ollama one, the test asks that model and brings no list: the last list stays.
      names = r.models || names;
      models.hidden = !names.length;
      if (!names.length) return false;
      pick = createSelect('Model', names.map((m) => [m, m]), names.includes(pick?.value) ? pick.value : names[0]);
      pick.addEventListener('change', describe);
      clear(models, field('Model', pick), h('div', { class: 'row' }, use));
      describe();
      return false;
    }));
    clear(pane, field('Ollama address', url), h('p', { class: 'small muted' }, 'Ollama must be running on this PC or your network.'),
      h('div', { class: 'row' }, find), models, privacy);
    describe();
  };

  const draw = () => { clear(status); (kind === 'hosted' ? drawHosted : drawLocal)(); };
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
