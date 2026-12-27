// The state marks (docs/designs/app-looks.md): the state by shape first, then by colour. A filled
// square works (it turns), a filled diamond wants a yes, an open one asks, a cross failed, a tick
// is done, an open square was stopped, two bars are paused.
const SHAPES = {
  run: '<rect x="2" y="2" width="8" height="8" fill="currentColor"/>',
  need: '<path d="M6 0L12 6L6 12L0 6Z" fill="currentColor"/>',
  ask: '<path d="M6 .9L11.1 6L6 11.1L.9 6Z" fill="none" stroke="currentColor" stroke-width="1.8"/>',
  fail: '<path d="M2 2L10 10M10 2L2 10" fill="none" stroke="currentColor" stroke-width="2.6"/>',
  ok: '<path d="M1.5 6.5L4.7 9.7L10.8 2.6" fill="none" stroke="currentColor" stroke-width="1.8" pathLength="1"/>',
  stop: '<rect x="2.9" y="2.9" width="6.2" height="6.2" fill="none" stroke="currentColor" stroke-width="1.8"/>',
  pause: '<path d="M3.5 2V10M8.5 2V10" fill="none" stroke="currentColor" stroke-width="2.4"/>',
};

/** A mark as an SVG element; `label` names it for a screen reader (without one it is decoration). */
export function mark(kind, label = '') {
  const t = document.createElement('template');
  t.innerHTML = `<svg class="mark ${kind}" viewBox="0 0 12 12" width="12" height="12">${SHAPES[kind] || ''}</svg>`;
  const svg = t.content.firstChild;
  if (label) { svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', label); } else svg.setAttribute('aria-hidden', 'true');
  return svg;
}

/** The mark of a task in a list ('' for one that finished). kind: run.js kindOf; ask: 'question' or not. */
export const markOf = (kind, status, ask) => (kind === 'work' ? 'run' : kind === 'need' ? (ask === 'question' ? 'ask' : 'need')
  : kind === 'paused' ? 'pause' : kind === 'stop' ? (status === 'stopped' ? 'stop' : 'fail') : '');
