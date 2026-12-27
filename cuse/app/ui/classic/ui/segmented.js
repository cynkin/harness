// A segmented control: a few exclusive choices side by side (radiogroup). One tab stop; arrows move
// and choose, Home and End jump, as the ARIA radio pattern asks.
import { h } from '../dom.js';

export function segmented(label, options, value, onChange) {
  let cur = value;
  const root = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': label });
  const draw = () => {
    root.replaceChildren(...options.map(([k, t]) => h('button', {
      type: 'button', role: 'radio', 'aria-checked': String(cur === k), tabindex: cur === k ? '0' : '-1',
      class: `seg${cur === k ? ' on' : ''}`, dataset: { v: k }, onclick: () => choose(k),
    }, t)));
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
