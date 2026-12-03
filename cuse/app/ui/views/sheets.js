// Centred sheets: preview, confirm, diagnostics, first run, and the palette's frame. One at a time.
import { h, clear, button, iconButton } from '../dom.js';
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

// --- Preview: a file of a run, text in monospace or a picture ---

export async function openPreview(sid, path) {
  const name = path.split(/[\\/]/).pop();
  // A drawer from the right, beside the Files tab it was opened from: the task stays in sight.
  const body = h('div', { class: 'preview-body' }, h('p', { class: 'muted' }, 'Loading…'));
  openDrawer({ title: name, kicker: 'File preview', label: `Preview of ${name}`, body, width: Math.min(720, Math.round(innerWidth * 0.56)) });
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

/** A select (ui/select.js): options are [value, label, consequence?]. */
export function select(label, options, value) {
  return createSelect(label, options, value);
}
export const field = (label, control) => h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), control);

// --- First run ---

export function openFirstRun() {
  const providers = state.info?.providers || [];
  const hosted = providers.filter((p) => p.needs_key ?? p.kind !== 'ollama');
  const local = providers.find((p) => p.kind === 'ollama');
  let kind = hosted.length ? 'hosted' : 'local';
  const seg = segmented('Kind of model', [['hosted', 'A hosted model (key)'], ['local', 'A local model (Ollama)']], kind, (k) => { kind = k; draw(); });
  const pane = h('div', { class: 'fr-pane' });
  const status = h('div', { class: 'test-result', role: 'status' });
  const done = button('Start using the app', () => s.close(), { kind: 'primary', hidden: true });

  const draw = () => {
    clear(status);
    if (kind === 'hosted') {
      const prov = createSelect('Provider', hosted.map((p) => [p.name, p.name, p.url]), hosted[0]?.name);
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
