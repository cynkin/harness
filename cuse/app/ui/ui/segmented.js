// A segmented control: a few exclusive choices side by side (radiogroup). One tab stop; arrows move
// and choose, Home and End jump, as the ARIA radio pattern asks.
import { h } from '../dom.js';

export function segmented(label, options, value, onChange) {
  let cur = value;
  const seg = options.map(([k, t]) => h('button', { type: 'button', role: 'radio', class: 'seg', dataset: { v: k }, onclick: () => choose(k) }, t));
  // One thumb slides to the choice (look.css): --i is its place, --n how many there are.
  const root = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': label, style: `--n:${options.length}` }, h('i', { class: 'seg-thumb', 'aria-hidden': 'true' }), seg);
  const draw = () => {
    seg.forEach((b) => { const on = b.dataset.v === String(cur); b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; b.classList.toggle('on', on); });
    root.style.setProperty('--i', String(Math.max(0, options.findIndex(([k]) => k === cur))));
  };
  function choose(k, focus = false) {
    if (k === cur) return;
    cur = k; draw();
    if (focus) root.querySelector(`[data-v="${CSS.escape(k)}"]`)?.focus();
    onChange(k);
  }
  root.addEventListener('keydown', (ev) => {
    const i = options.findIndex(([k]) => k === cur), n = options.length;
    const to = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: n - 1 }[ev.key];
    if (to == null) return;
    ev.preventDefault();
    choose(options[(to + n) % n][0], true);
  });
  draw();
  return root;
}
