// Tooltips for the whole app, by delegation: any element with a title (or data-tip) gets a small
// ink label instead of the browser's. A shortcut in the text, "Settings (Ctrl+,)", or in
// aria-keyshortcuts, is drawn as keys so the label teaches it. Hover waits a moment; keyboard focus
// shows it at once; Esc, a press, a scroll or leaving hides it. The text stays available to screen
// readers through aria-describedby while it shows (and an icon-only control keeps its aria-label).
import { place, layer, keyChips } from './pop.js';

const DELAY = 500, WARM = 300;     // the first waits; the next one, soon after, comes at once
let warmAt = -Infinity;
let tip = null, target = null, timer = 0;

function textOf(el) {
  if (el.hasAttribute('title')) {
    const t = el.getAttribute('title');
    el.removeAttribute('title');
    if (t) el.dataset.tip = t;
  }
  return el.dataset.tip || '';
}

function split(text, el) {
  const m = /\s*\(((?:Ctrl|Alt|Shift|Esc|Enter|\?|F\d)[^)]*)\)\s*$/.exec(text);
  if (m) return [text.slice(0, m.index), m[1]];
  const ks = el.getAttribute('aria-keyshortcuts');
  return [text, ks ? ks.split(' ')[0].replace(/Control/g, 'Ctrl') : ''];
}

function show(el, now) {
  clearTimeout(timer);
  const text = textOf(el);
  if (!text) return;
  timer = setTimeout(() => {
    if (!el.isConnected) return;
    hide();
    const [words, keys] = split(text, el);
    tip = document.createElement('div');
    tip.className = 'tip';
    tip.id = 'tip';
    tip.setAttribute('role', 'tooltip');
    const w = document.createElement('span'); w.className = 'tip-text'; w.textContent = words;
    tip.append(w);
    if (keys) { const k = document.createElement('span'); k.className = 'tip-keys'; k.append(keyChips(keys)); tip.append(k); }
    layer().append(tip);
    const rail = el.closest('.rail');
    place(tip, el, rail ? { side: 'right' } : { side: 'top', align: 'center' });
    target = el;
    el.setAttribute('aria-describedby', 'tip');
  }, now || performance.now() - warmAt < WARM ? 0 : DELAY);
}

export function hide() {
  clearTimeout(timer);
  if (target) { target.removeAttribute('aria-describedby'); target = null; }
  if (tip) { warmAt = performance.now(); tip.remove(); tip = null; }
}

export function mountTooltips() {
  const host = (t) => t?.closest?.('[title],[data-tip]');
  document.addEventListener('pointerover', (ev) => {
    const el = host(ev.target);
    if (!el || el === target) return;
    if (el.closest('.sel-pop,.menu-pop')) return;
    show(el, false);
  });
  document.addEventListener('pointerout', (ev) => {
    const el = host(ev.target);
    if (el && !el.contains(ev.relatedTarget)) hide();
  });
  document.addEventListener('focusin', (ev) => {
    const el = host(ev.target);
    if (el && el === ev.target && el.matches(':focus-visible')) show(el, true);
    else hide();
  });
  document.addEventListener('focusout', hide);
  document.addEventListener('pointerdown', hide, true);
  document.addEventListener('scroll', hide, true);
  document.addEventListener('keydown', (ev) => { if (tip && ev.key === 'Escape') hide(); }, true);
}
