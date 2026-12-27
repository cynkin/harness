// The model and its effort in one chip ("flash · medium"): the list holds the models, then a rule
// and the effort levels. Picking either keeps the list open, so both can be set in one visit; Esc,
// Tab or a press outside closes it. `.model` and `.effort` read and write; "change" fires on a pick.
// Keyboard as ui/select.js: Up/Down/Home/End move across both groups, Enter or Space picks,
// letters jump. ARIA: a button and a listbox with two labelled groups of options.
import { place, layer, onOutside, typeahead } from './pop.js';
import { byHand, keysOk } from './gesture.js';

let seq = 0;
const norm = (o) => (Array.isArray(o) ? { value: o[0], label: o[1], hint: o[2] || '' } : { hint: '', ...o });

/**
 * models, efforts: [value, label, hint?] arrays. model, effort: the starting values.
 * The chip shows the model's label, and the effort's label after a dot unless effort is ''.
 */
export function createModelPick(models, model, efforts, effort) {
  const id = `mp-${++seq}`;
  const groups = { model: models.map(norm), effort: efforts.map(norm) };
  const cur = {
    model: groups.model.some((o) => o.value === model) ? model : groups.model[0]?.value ?? '',
    effort: groups.effort.some((o) => o.value === effort) ? effort : groups.effort[0]?.value ?? '',
  };
  // Every pickable row in order, so the arrows walk both groups as one list.
  const rows = [...groups.model.map((o) => ({ ...o, kind: 'model' })), ...groups.effort.map((o) => ({ ...o, kind: 'effort' }))];

  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'sel ec-chip mp';
  btn.setAttribute('aria-haspopup', 'listbox');
  btn.setAttribute('aria-expanded', 'false');
  btn.dataset.sel = '';
  const face = document.createElement('span'); face.className = 'sel-face';
  const effFace = document.createElement('span'); effFace.className = 'mp-effort';
  btn.append(face, effFace);

  const label = (kind) => groups[kind].find((o) => o.value === cur[kind])?.label || '';
  const draw = () => {
    face.textContent = label('model');
    effFace.textContent = cur.effort ? label('effort').toLowerCase() : '';
    effFace.hidden = !cur.effort;
    btn.setAttribute('aria-label', `Model: ${label('model')}. Effort: ${label('effort')}`);
    btn.title = cur.effort ? `${label('model')}, ${label('effort').toLowerCase()} effort` : `${label('model')}, effort as Settings says`;
  };
  draw();

  for (const kind of ['model', 'effort']) {
    Object.defineProperty(btn, kind, {
      get: () => cur[kind],
      set: (v) => { if (groups[kind].some((o) => o.value === String(v ?? ''))) { cur[kind] = String(v ?? ''); draw(); } },
    });
  }

  let pop = null, active = 0, stop = null;
  const find = typeahead();
  const opts = () => (pop ? [...pop.querySelectorAll('.sel-opt')] : []);

  function group(kind, title) {
    const g = document.createElement('div');
    g.setAttribute('role', 'group');
    const head = document.createElement('div');
    head.className = 'mp-head'; head.id = `${id}-${kind}`; head.textContent = title;
    g.setAttribute('aria-labelledby', head.id);
    g.className = `mp-group mp-g-${kind}`;
    g.append(head);
    rows.forEach((o, i) => {
      if (o.kind !== kind) return;
      const li = document.createElement('div');
      li.className = 'sel-opt';
      li.id = `${id}-${i}`;
      li.setAttribute('role', 'option');
      li.dataset.i = String(i);
      const t = document.createElement('span'); t.className = 'sel-opt-label'; t.textContent = o.label;
      li.append(t);
      if (o.hint && kind === 'model') { const s = document.createElement('span'); s.className = 'sel-opt-hint'; s.textContent = o.hint; li.append(s); }
      else if (o.hint) li.title = o.hint;   // effort levels are one row of pills; the hint is the tooltip
      li.addEventListener('pointermove', () => mark(i, false));
      li.addEventListener('click', () => { if (byHand(li)) pick(i); });   // a program's Invoke picks nothing (gesture.js)
      g.append(li);
    });
    return g;
  }

  function selected() {
    for (const li of opts()) { const o = rows[+li.dataset.i]; li.setAttribute('aria-selected', String(cur[o.kind] === o.value)); }
  }

  function open() {
    if (pop || btn.disabled) return;
    active = Math.max(0, rows.findIndex((o) => o.kind === 'model' && o.value === cur.model));
    pop = document.createElement('div');
    pop.className = 'sel-pop mp-pop';
    pop.id = id;
    pop.setAttribute('role', 'listbox');
    pop.setAttribute('aria-label', 'Model and effort');
    pop.tabIndex = -1;
    const rule = document.createElement('div'); rule.className = 'menu-rule'; rule.setAttribute('role', 'separator');
    pop.append(group('model', 'Model'), rule, group('effort', 'Effort'));
    selected();
    pop.addEventListener('keydown', keys);
    layer().append(pop);
    place(pop, btn, { side: 'bottom', align: 'end' });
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
    active = Math.max(0, Math.min(rows.length - 1, i));
    for (const li of opts()) li.classList.toggle('on', +li.dataset.i === active);
    pop?.setAttribute('aria-activedescendant', `${id}-${active}`);
    if (scroll) pop?.querySelector(`#${id}-${active}`)?.scrollIntoView({ block: 'nearest' });
  }

  function pick(i) {
    const o = rows[i];
    if (!o || cur[o.kind] === o.value) return;
    cur[o.kind] = o.value; draw(); selected();
    btn.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function keys(ev) {
    const k = ev.key;
    if (k === 'ArrowDown') mark(active + 1);
    else if (k === 'ArrowUp') mark(active - 1);
    else if (k === 'Home' || k === 'PageUp') mark(0);
    else if (k === 'End' || k === 'PageDown') mark(rows.length - 1);
    else if (k === 'Enter' || k === ' ') { if (keysOk()) pick(active); }   // not after a focus move nobody made
    else if (k === 'Escape') { ev.stopPropagation(); close(true); }
    else if (k === 'Tab') { close(false); return; }
    else {
      const i = find(k, rows, active, (o) => o.label);
      if (i < 0) return;
      mark(i);
    }
    ev.preventDefault();
  }

  btn.addEventListener('click', () => (pop ? close(true) : open()));
  btn.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') { ev.preventDefault(); open(); }
  });
  return btn;
}
