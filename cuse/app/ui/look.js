// The old and the new look (docs/designs/app-looks.md). The new one is at /, the one before it is
// frozen at /classic/; both are pages of the same server, so they show the same tasks, live.
export const LOOKS = { new: '/', classic: '/classic/' };
export const look = () => (location.pathname.startsWith(LOOKS.classic) ? 'classic' : 'new');
export const otherLook = () => (look() === 'classic' ? 'new' : 'classic');
/** A second window, opened to compare: it keeps its look and leaves the app's choice alone. */
export const isBeside = () => new URLSearchParams(location.search).get('beside') === '1';

const CARRY = 'cuse.look-carry';

/** This window goes to the other look. `carry` is where the person was: takeCarried() there. */
export function switchLook(carry = null) {
  const to = otherLook();
  try {
    if (carry) sessionStorage.setItem(CARRY, JSON.stringify(carry));
    if (!isBeside()) localStorage.setItem('cuse.look', JSON.stringify(to));
  } catch { /* storage may be off: the switch still works */ }
  location.assign(LOOKS[to] + location.search);
}

/** What a switch carried over, once; null when this page was opened any other way. */
export function takeCarried() {
  try {
    const v = sessionStorage.getItem(CARRY);
    sessionStorage.removeItem(CARRY);
    return v ? JSON.parse(v) : null;
  } catch { return null; }
}

/** The other look in a second window, the two side by side where the shell can place them. */
export function openBeside() {
  const to = otherLook();
  const api = window.pywebview?.api;
  if (typeof api?.open_beside === 'function') { api.open_beside(to); return; }
  const shell = window.__TAURI__?.event;
  if (shell) { shell.emit('cuse-open-beside', to)?.catch?.(() => {}); return; }
  const q = new URLSearchParams(location.search);
  q.set('beside', '1');
  window.open(`${LOOKS[to]}?${q}`, '_blank');
}
