// Updates (docs/designs/distribution.md, "Updates"). The server reads the release manifest; this
// shows a dismissable banner for a newer release, or, when an update is required (critical, or
// this version is below min_version), a screen that covers the app with only "Update now". The
// server refuses new runs too, so this screen is not the only guard.
import { h, clear } from '../dom.js';
import { get } from '../api.js';
import { icon } from '../icons.js';

const EVERY = 3 * 3600 * 1000;
let last = null;

function updateNow(btn, note) {
  const ev = window.__TAURI__?.event;
  if (!ev?.emit) { note.textContent = 'Install the new version from the cuse releases page, then start cuse again.'; return; }
  btn.disabled = true;
  btn.textContent = 'Updating…';
  note.textContent = 'cuse downloads the update, installs it and restarts.';
  ev.emit('cuse-update-now').catch((e) => { btn.disabled = false; btn.textContent = 'Update now'; note.textContent = `The update could not start: ${e}`; });
}

function dismissed(v) { try { return localStorage.getItem('cuse.updateDismissed') === v; } catch { return false; } }
function dismiss(v) { try { localStorage.setItem('cuse.updateDismissed', v); } catch { /* only for now */ } }

function draw(s) {
  document.querySelector('.upd-block')?.remove();
  document.querySelector('.upd-banner')?.remove();
  if (s.required) {
    const note = h('p', { class: 'upd-note muted', role: 'status' });
    const btn = h('button', { class: 'btn primary upd-go', type: 'button' }, 'Update now');
    btn.addEventListener('click', () => updateNow(btn, note));
    const box = h('div', { class: 'upd-block', role: 'alertdialog', 'aria-modal': 'true', 'aria-labelledby': 'upd-title' },
      h('div', { class: 'upd-card' },
        h('span', { class: 'upd-icon', 'aria-hidden': 'true' }, icon('alert')),
        h('h2', { id: 'upd-title' }, `Update cuse to ${s.latest}`),
        h('p', null, s.reason, ' Tasks cannot start until cuse is updated.'),
        s.notes ? h('p', { class: 'upd-notes' }, s.notes) : null,
        btn, note));
    document.body.append(box);
    // Keys stay inside the screen: nothing behind it can be reached.
    box.addEventListener('keydown', (ev) => { if (ev.key === 'Tab') { ev.preventDefault(); btn.focus(); } if (ev.key === 'Escape') ev.preventDefault(); }, true);
    btn.focus();
    return;
  }
  if (s.newer && !dismissed(s.latest)) {
    const note = h('span', { class: 'upd-note' });
    const btn = h('button', { class: 'btn small primary', type: 'button' }, 'Update now');
    btn.addEventListener('click', () => updateNow(btn, note));
    const bar = h('div', { class: 'upd-banner', role: 'status' },
      icon('download'), h('span', null, `cuse ${s.latest} is available.`, s.notes ? ` ${s.notes}` : ''), note, btn,
      h('button', { class: 'tb-btn', type: 'button', 'aria-label': 'Dismiss', title: 'Not now', onclick: () => { dismiss(s.latest); bar.remove(); } }, icon('x')));
    document.body.append(bar);
  }
}

export async function checkUpdate(refresh = false) {
  try {
    const s = await get(`/api/update${refresh ? '?refresh=1' : ''}`);
    if (JSON.stringify(s) !== JSON.stringify(last)) { last = s; draw(s); }
    return s;
  } catch { return null; }
}

export function watchUpdates() {
  checkUpdate(true);
  setInterval(() => checkUpdate(true), EVERY);
}
