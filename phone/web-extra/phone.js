// The phone bootstrap (phone/build-web.mjs puts it in place of the desktop's own app.js tag).
// Paired: make the relay transport, set globalThis.CUSE_TRANSPORT, then load the desktop app.
// Not paired: show the pairing screen first; when it finishes, load the app the same way.
import { createTransport, idbStore, pair, parsePairLink, deviceName } from '../transport.js';
import { passwordSheet } from './password-sheet.js';
import { pairingScreen } from './pairing.js';
import { phoneSafeHtml } from './safe-page.js';

// artifacts.js shows an agent-made page on the phone only after this has cleaned it.
globalThis.cusePhoneSafeHtml = phoneSafeHtml;

// A deep link can arrive before the pairing screen exists; the screen picks it up.
window.cusePairLink = (link) => { window.__cusePendingLink = link; };
await import('./native.js');                 // the Android app's scanner and deep links

const store = idbStore();
const socket = (url) => new WebSocket(url);

function banner() {
  const el = document.createElement('div');
  el.className = 'phone-banner'; el.hidden = true; el.setAttribute('role', 'status');
  document.body.append(el);
  return el;
}

async function start(rec) {
  const bar = banner();
  const toast = (text, kind) => {
    // The desktop's toast lives in app.js, which is loaded below; fall back to the banner before that.
    if (globalThis.cuseToast) globalThis.cuseToast(text, kind);
    else { bar.hidden = false; bar.textContent = text; setTimeout(() => { bar.hidden = true; }, 4000); }
  };
  const t = createTransport({
    pairing: rec, store, socket, toast,
    askPassword: passwordSheet,
    onPc: (on, why) => {
      bar.hidden = on;
      bar.textContent = why === 'relay' ? 'Connecting to the relay…' : 'Laptop offline. Waiting for it to come back.';
    },
    onUnpaired: () => { location.reload(); },
  });
  globalThis.CUSE_TRANSPORT = t;
  document.documentElement.classList.add('phone');
  const app = await import('../app.js');
  globalThis.cuseToast = app.toast;
  panesButton();
}

// The run's side panels open full screen from a button at the top right, shown while a run has them.
function panesButton() {
  const root = document.documentElement;
  const btn = document.createElement('button');
  btn.type = 'button'; btn.className = 'phone-panes-btn';
  btn.setAttribute('aria-label', 'Progress, files and details');
  btn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/></svg>';
  btn.addEventListener('click', () => {
    const open = root.classList.toggle('phone-panes-open');
    btn.setAttribute('aria-expanded', String(open));
  });
  document.body.append(btn);
  const check = () => {
    const has = !!document.querySelector('.pn-dock.pn-right, .pn-dock.pn-bottom');
    root.classList.toggle('phone-has-panes', has);
    if (!has) root.classList.remove('phone-panes-open');
  };
  new MutationObserver(check).observe(document.body, { childList: true, subtree: true });
  check();
  // A new screen (another run, Settings) closes the panels.
  window.addEventListener('popstate', () => root.classList.remove('phone-panes-open'));
}

async function main() {
  let rec = null;
  try { rec = await store.get('pairing'); } catch { /* private mode: pair every time */ }
  if (rec && rec.keys && rec.device) return start(rec);
  const rec2 = await pairingScreen({
    store, socket, pair, parsePairLink, deviceName,
    scan: () => (typeof window.cuseScan === 'function' ? window.cuseScan() : null),
    hasScan: () => typeof window.cuseScan === 'function',
  });
  return start(rec2);
}

main().catch((e) => {
  document.body.textContent = `The app could not start. ${e && e.message ? e.message : e}`;
});
