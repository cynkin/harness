// A menu under a button ("..." and other action menus). Items: [label, fn, cls?, {kbd, hint}?],
// a Node, or '-' for a rule; {checked: true|false} makes an on/off item with a tick. Keyboard: Enter, Space or Down opens on the first item, Up on the last;
// Up/Down/Home/End move; letters jump; Esc closes and returns focus; Tab closes.
// Shortcuts show at the right of an item so the menu teaches them.
import { place, layer, onOutside, typeahead, keyChips } from './pop.js';
import { icon } from '../icons.js';
import { glide } from './glide.js';

let seq = 0;

export function createMenu(label, items, opts = {}) {
  const id = `menu-${++seq}`;
  const b = document.createElement('button');
  b.type = 'button';
  b.setAttribute('aria-haspopup', 'menu');
  b.setAttribute('aria-expanded', 'false');
  if (opts.iconOnly) {
    b.className = 'btn-icon menu-trigger';
    b.setAttribute('aria-label', label);
    b.title = opts.title || label;
    b.append(icon(opts.icon || 'dots'));
  } else {
    b.className = `btn ${opts.kind || 'quiet'} menu-trigger`;
    if (opts.title) b.title = opts.title;
    if (opts.icon) b.append(icon(opts.icon));
    const s = document.createElement('span'); s.textContent = label; b.append(s);
  }
  let pop = null, stop = null;
  const find = typeahead();
  const entries = () => (pop ? [...pop.querySelectorAll('[role^=menuitem]:not([aria-disabled="true"])')] : []);

  function open(at = 0) {
    if (pop) return;
    pop = document.createElement('div');
    pop.className = 'menu-pop';
    pop.id = id;
    pop.setAttribute('role', 'menu');
    pop.setAttribute('aria-label', label);
    for (const it of items.filter(Boolean)) {
      if (it === '-') { const hr = document.createElement('div'); hr.className = 'menu-rule'; hr.setAttribute('role', 'separator'); pop.append(hr); continue; }
      if (it instanceof Node) { pop.append(it); continue; }
      const [text, fn, cls, more = {}] = it;
      const mi = document.createElement('button');
      mi.type = 'button';
      mi.className = `menu-item${cls ? ` ${cls}` : ''}`;
      // {checked}: an item that is on or off (the Layout menu's modules), with a tick slot at its left.
      const check = typeof more.checked === 'boolean';
      mi.setAttribute('role', check ? 'menuitemcheckbox' : 'menuitem');
      if (check) {
        mi.setAttribute('aria-checked', String(more.checked));
        mi.classList.add('menu-check');
        const tick = document.createElement('span'); tick.className = 'menu-tick'; tick.setAttribute('aria-hidden', 'true');
        if (more.checked) tick.append(icon('check'));
        mi.append(tick);
      }
      mi.tabIndex = -1;
      const main = document.createElement('span'); main.className = 'menu-item-text';
      const t = document.createElement('span'); t.textContent = text; main.append(t);
      if (more.hint) { const hn = document.createElement('span'); hn.className = 'menu-item-hint'; hn.textContent = more.hint; main.append(hn); }
      mi.append(main);
      if (more.kbd) { const k = document.createElement('span'); k.className = 'menu-kbd'; k.append(keyChips(more.kbd)); mi.append(k); mi.setAttribute('aria-keyshortcuts', more.kbd.replace(/Ctrl/g, 'Control')); }
      mi.addEventListener('click', () => { close(true); fn(); });
      mi.addEventListener('focus', () => glide(pop, mi));
      mi.addEventListener('pointermove', () => mi.focus({ preventScroll: true }));
      pop.append(mi);
    }
    pop.addEventListener('keydown', keys);
    layer().append(pop);
    place(pop, b, { side: 'bottom', align: opts.align || 'end' });
    b.setAttribute('aria-expanded', 'true');
    b.setAttribute('aria-controls', id);
    const all = entries();
    (at < 0 ? all[all.length - 1] : all[0])?.focus({ preventScroll: true });
    stop = onOutside([pop, b], () => close(false));
  }

  function close(refocus) {
    if (!pop) return;
    stop?.(); stop = null;
    pop.remove(); pop = null;
    b.setAttribute('aria-expanded', 'false');
    b.removeAttribute('aria-controls');
    if (refocus && b.isConnected) b.focus({ preventScroll: true });
  }

  function keys(ev) {
    const all = entries();
    const i = all.indexOf(document.activeElement);
    const k = ev.key;
    if (k === 'ArrowDown') all[(i + 1) % all.length]?.focus();
    else if (k === 'ArrowUp') all[(i - 1 + all.length) % all.length]?.focus();
    else if (k === 'Home') all[0]?.focus();
    else if (k === 'End') all[all.length - 1]?.focus();
    else if (k === 'Escape') { ev.stopPropagation(); close(true); }
    else if (k === 'Tab') { close(false); return; }
    else {
      const n = find(k, all, i, (x) => x.querySelector('.menu-item-text span')?.textContent || '');
      if (n < 0) return;
      all[n].focus();
    }
    ev.preventDefault();
  }

  b.addEventListener('click', () => (pop ? close(true) : open(0)));
  b.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown') { ev.preventDefault(); open(0); }
    else if (ev.key === 'ArrowUp') { ev.preventDefault(); open(-1); }
  });
  const wrap = document.createElement('span');
  wrap.className = 'menu-wrap';
  wrap.append(b);
  return wrap;
}
