// A key chosen by pressing it: click, press the keys, and they are the field's value. Esc or leaving keeps the old one.
import { h, clear, button } from '../dom.js';
import { chordOf, keyLabel } from './keys.js';

const ASK = 'Press the new keys, or Esc to keep the old.';
const WRONG = 'Hold Ctrl or Alt and press a letter, a digit or F1 to F12. Esc keeps the old.';

/** `value` as cuse.toml writes it; `usual` is the key it has when nobody chose one. */
export function keyField(label, value, usual, hint = '') {
  let now = value || usual, live = false;
  const pick = h('button', { class: 'btn keyfield', type: 'button', 'aria-label': label, onclick: () => (live ? stop() : start()) });
  const back = button(`Use ${keyLabel(usual)}`, () => { stop(); take(usual); }, { kind: 'quiet' });
  const note = h('span', { class: 'small muted', role: 'status' });
  pick.addEventListener('blur', () => stop());

  function draw(say = '') {
    clear(pick, live ? h('span', null, 'Press keys') : h('span', { class: 'fkbd' }, keyLabel(now)));
    pick.setAttribute('aria-pressed', String(live));
    pick.setAttribute('aria-description', keyLabel(now));
    back.hidden = live || now === usual;
    note.textContent = say || (live ? ASK : hint);
  }
  function start() { live = true; addEventListener('keydown', onKey, true); draw(); }
  function stop() { if (live) { live = false; removeEventListener('keydown', onKey, true); draw(); } }
  function take(key) {
    if (key === now) return;
    now = key; draw();
    pick.dispatchEvent(new Event('input', { bubbles: true }));        // an unsaved change, for ui/drafts.js
  }
  function onKey(ev) {
    if (!ev.isTrusted) return;
    ev.preventDefault(); ev.stopImmediatePropagation();               // none of the app's own shortcuts meanwhile
    if (ev.repeat || ['Control', 'Alt', 'Shift', 'Meta', 'AltGraph'].includes(ev.key)) return;
    if (ev.key === 'Escape' && !ev.ctrlKey && !ev.altKey && !ev.metaKey) { stop(); return; }
    const key = chordOf(ev);
    if (!key) { draw(WRONG); return; }
    stop(); take(key);
  }
  draw();
  return { el: h('div', { class: 'field keyfield-box' }, h('span', { class: 'field-label' }, label), h('div', { class: 'keyfield-row' }, pick, back), note),
    get value() { return now; } };
}
