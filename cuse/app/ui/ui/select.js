// A select that says what a choice does: the trigger shows the chosen option, the list shows each
// option with its consequence on a second line. Drop-in for <select>: `.value` reads and writes,
// a "change" event fires, `.disabled` / `.hidden` / `.title` are the button's own.
// Keyboard: Enter, Space, Alt+Down or Up/Down open; Up/Down/Home/End move; letters jump (type-ahead);
// Enter or Space picks; Esc or Tab closes without a change. ARIA: button + listbox + options.
import { place, layer, onOutside, typeahead } from './pop.js';
import { byHand, dropPress, keysOk } from './gesture.js';
import { glide } from './glide.js';

let seq = 0;

/**
 * options: [value, label, hint?] arrays (or {value, label, hint}).
 * opts.prefix: a quiet word before the value on the trigger ("Effort").
 * opts.cls: extra classes for the trigger.
 */
export function createSelect(label, options, value, opts = {}) {
  const id = `sel-${++seq}`;
  const list = options.map((o) => (Array.isArray(o) ? { value: o[0], label: o[1], hint: o[2] || '' } : { hint: '', ...o }));
  let cur = list.some((o) => o.value === value) ? value : list[0]?.value ?? '';
  const face = document.createElement('span'); face.className = 'sel-face';
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = `sel ${opts.cls || 'input'}`.trim();
  btn.setAttribute('aria-haspopup', 'listbox');
  btn.setAttribute('aria-expanded', 'false');
  btn.setAttribute('aria-label', label);
  btn.dataset.sel = '';
  if (opts.prefix) { const p = document.createElement('span'); p.className = 'sel-pre'; p.textContent = opts.prefix; btn.append(p); }
  const chev = document.createElement('span'); chev.className = 'sel-chev'; chev.setAttribute('aria-hidden', 'true');
  btn.append(face, chev);

  let pop = null, active = 0, stop = null;
  const find = typeahead();
  const draw = () => {
    const o = list.find((x) => x.value === cur);
    face.textContent = o ? o.label : '';
    btn.setAttribute('aria-label', `${label}: ${o ? o.label : ''}`);
  };
  draw();

  Object.defineProperty(btn, 'value', {
    get: () => cur,
    set: (v) => { if (list.some((o) => o.value === String(v ?? ''))) { cur = String(v ?? ''); draw(); } },
  });
  // A <select> exposes its options; a few callers read them.
  btn.options = list;

  function open() {
    if (pop || btn.disabled) return;
    active = Math.max(0, list.findIndex((o) => o.value === cur));
    pop = document.createElement('div');
    pop.className = 'sel-pop';
    pop.id = id;
    pop.setAttribute('role', 'listbox');
    pop.setAttribute('aria-label', label);
    pop.tabIndex = -1;
    list.forEach((o, i) => {
      const li = document.createElement('div');
      li.className = 'sel-opt';
      li.id = `${id}-${i}`;
      li.setAttribute('role', 'option');
      li.setAttribute('aria-selected', String(o.value === cur));
      const t = document.createElement('span'); t.className = 'sel-opt-label'; t.textContent = o.label;
      li.append(t);
      if (o.hint) { const s = document.createElement('span'); s.className = 'sel-opt-hint'; s.textContent = o.hint; li.append(s); }
      li.addEventListener('pointermove', () => mark(i, false));
      li.addEventListener('click', () => { if (byHand(li)) pick(i); });   // a program's Invoke picks nothing (gesture.js)
      pop.append(li);
    });
    pop.addEventListener('keydown', keys);
    layer().append(pop);
    place(pop, btn, { side: 'bottom', align: 'start', match: true });
    btn.setAttribute('aria-expanded', 'true');
    btn.setAttribute('aria-controls', id);
    mark(active, true);
    pop.focus({ preventScroll: true });
    stop = onOutside([pop, btn], () => close(false));
  }

  function close(refocus = true) {
    if (!pop) return;
    stop?.(); stop = null;
    pop.remove(); pop = null;
    btn.setAttribute('aria-expanded', 'false');
    btn.removeAttribute('aria-controls');
    if (refocus) btn.focus({ preventScroll: true });
  }

  function mark(i, scroll = true) {
    active = Math.max(0, Math.min(list.length - 1, i));
    if (!pop) return;
    [...pop.children].forEach((li, n) => li.classList.toggle('on', n === active));
    glide(pop, pop.children[active]);
    pop.setAttribute('aria-activedescendant', `${id}-${active}`);
    if (scroll) pop.children[active]?.scrollIntoView({ block: 'nearest' });
  }

  function pick(i) {
    const v = list[i]?.value;
    close(true);
    if (v == null || v === cur) return;
    cur = v; draw();
    btn.dispatchEvent(new Event('change', { bubbles: true }));
    btn.dispatchEvent(new Event('input', { bubbles: true }));
  }

  function keys(ev) {
    const k = ev.key;
    if (k === 'ArrowDown') mark(active + 1);
    else if (k === 'ArrowUp') mark(active - 1);
    else if (k === 'Home' || k === 'PageUp') mark(0);
    else if (k === 'End' || k === 'PageDown') mark(list.length - 1);
    else if (k === 'Enter' || k === ' ') { dropPress(); if (keysOk()) pick(active); }   // not after a focus move nobody made
    else if (k === 'Escape') { ev.stopPropagation(); close(true); }
    else if (k === 'Tab') { close(false); return; }
    else {
      const i = find(k, list, active, (o) => o.label);
      if (i < 0) return;
      mark(i);
    }
    ev.preventDefault();
  }

  btn.addEventListener('click', () => (pop ? close(true) : open()));
  btn.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') { ev.preventDefault(); open(); }
    else if (!pop && keysOk() && ev.key.length === 1 && /\S/.test(ev.key) && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
      // Type-ahead on the closed control changes the value, as a native select does.
      const i = find(ev.key, list, list.findIndex((o) => o.value === cur), (o) => o.label);
      if (i >= 0) { ev.preventDefault(); if (list[i].value !== cur) { dropPress(); cur = list[i].value; draw(); btn.dispatchEvent(new Event('change', { bubbles: true })); } }
    }
  });
  return btn;
}
