// A drawer: a panel that slides from the edge it belongs to (a file's preview from the right,
// next to the Files tab) and leaves the task in sight. Focus moves in and is kept there; Esc, the
// close button or a press outside closes it and returns focus to what opened it. One at a time.
import { iconButton } from '../dom.js';

let open = null;

export const drawerOpen = () => !!open;
export const closeDrawer = () => open?.close();

/**
 * { title, label, body (Node), side: 'right' | 'left', width (px), onClose, kicker }
 * Returns { root, body, close }.
 */
export function openDrawer({ title, label, body, side = 'right', width = 560, onClose, kicker = '' }) {
  closeDrawer();
  const before = document.activeElement;
  const root = document.createElement('aside');
  root.className = `drawer from-${side}`;
  root.setAttribute('role', 'dialog');
  root.setAttribute('aria-modal', 'true');
  root.setAttribute('aria-label', label || title);
  root.style.setProperty('--drawer-w', `${width}px`);
  const head = document.createElement('div');
  head.className = 'drawer-head';
  const titles = document.createElement('div');
  titles.className = 'drawer-titles';
  if (kicker) { const k = document.createElement('span'); k.className = 'drawer-kicker'; k.textContent = kicker; titles.append(k); }
  const h = document.createElement('h2'); h.className = 'drawer-title'; h.textContent = title; h.tabIndex = -1;
  titles.append(h);
  head.append(titles, iconButton('x', 'Close (Esc)', () => close()));
  const scroll = document.createElement('div');
  scroll.className = 'drawer-body';
  scroll.append(body);
  root.append(head, scroll);
  const shade = document.createElement('div');
  shade.className = `drawer-shade from-${side}`;
  shade.addEventListener('pointerdown', () => close());
  root.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(); }
    else if (ev.key === 'Tab') trap(ev, root);
  });
  document.getElementById('layer').append(shade, root);
  document.getElementById('app').setAttribute('inert', '');
  function close() {
    if (!open || open.root !== root) return;
    open = null;
    const still = document.documentElement.classList.contains('reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;
    const gone = () => { root.remove(); shade.remove(); };
    if (still) gone();
    else { root.classList.add('closing'); shade.classList.add('closing'); setTimeout(gone, 160); }
    if (!document.querySelector('.set-shade:not([hidden])')) document.getElementById('app').removeAttribute('inert');
    onClose?.();
    if (before && document.contains(before)) before.focus({ preventScroll: true });
  }
  open = { root, close };
  requestAnimationFrame(() => (root.querySelector('[autofocus]') || h).focus({ preventScroll: true }));
  return { root, body: scroll, close };
}

function trap(ev, box) {
  const f = [...box.querySelectorAll('button,input,textarea,select,a[href],[tabindex]:not([tabindex="-1"])')].filter((x) => !x.disabled && x.offsetParent);
  if (!f.length) { ev.preventDefault(); return; }
  const first = f[0], last = f[f.length - 1];
  if (ev.shiftKey && (document.activeElement === first || !box.contains(document.activeElement) || document.activeElement.tabIndex < 0)) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
}
